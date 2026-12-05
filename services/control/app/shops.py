"""Control's only route to the shops: MCP over Streamable HTTP (stateless).

Each shop is a separate MCP server at {SHOPS_URL}/{merchant}/mcp. Responses are
returned raw; the firewall validates them before anything reaches the agent.
"""

from __future__ import annotations

import json
from typing import Any, Protocol

import httpx
from mcp import Client


class ShopError(Exception):
    pass


class ShopGateway(Protocol):
    merchants: list[str]

    async def search(self, merchant: str, query: str, category: str | None, limit: int) -> Any: ...
    async def get_product(self, merchant: str, sku: str) -> Any: ...
    async def create_checkout(self, merchant: str, items: list[dict[str, Any]],
                              delivery: dict[str, Any] | None = None) -> Any: ...
    async def get_checkout(self, merchant: str, checkout_id: str) -> Any: ...
    async def lookup(self, merchant: str, url: str) -> Any: ...
    async def admin_set_price(self, merchant: str, sku: str, unit_price: int) -> None: ...
    async def admin_reset(self) -> None: ...


def _unwrap(result: Any) -> Any:
    if result.is_error:
        text = " ".join(getattr(c, "text", "") for c in result.content)[:300]
        raise ShopError(text or "shop tool error")
    data = result.structured_content
    if data is None:
        texts = [getattr(c, "text", None) for c in result.content]
        if not texts or texts[0] is None:
            raise ShopError("empty shop response")
        try:
            data = json.loads(texts[0])
        except ValueError as exc:
            raise ShopError("shop response is not JSON") from exc
    if isinstance(data, dict) and set(data) == {"result"}:
        data = data["result"]
    if isinstance(data, dict) and set(data) == {"error"}:  # a real shop's page could not be read
        raise ShopError(str(data["error"])[:300])
    return data


class McpShopGateway:
    def __init__(self, base_url: str, merchants: list[str], admin_token: str, timeout: float = 10.0,
                 real_url: str = "") -> None:
        self.base_url = base_url.rstrip("/")
        self.test_merchants = list(merchants)
        # the real shops come from services/realshops, which keeps the one list (load_real_shops)
        self.real_shops: dict[str, dict[str, Any]] = {}
        self.real_merchants: list[str] = []
        self.merchants = list(self.test_merchants)
        self.real_url = real_url.rstrip("/")
        self.admin_token = admin_token
        self.timeout = timeout

    async def load_real_shops(self) -> bool:
        """Ask services/realshops for its shop list. False if it did not answer (try again later)."""
        if not self.real_url:
            return True
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as c:
                r = await c.get(f"{self.real_url}/shops")
            shops = r.json()["shops"]
            listed = {str(s["merchant"]): {"host": str(s["host"]), "name": str(s["name"]), "kind": str(s["kind"]),
                                           "country": str(s["country"])} for s in shops}
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return False
        listed = {m: s for m, s in listed.items() if m not in self.test_merchants}
        self.real_shops = listed
        self.real_merchants = list(listed)
        self.merchants = self.test_merchants + self.real_merchants
        return True

    async def _call(self, merchant: str, tool: str, args: dict[str, Any]) -> Any:
        if merchant not in self.merchants:
            raise ShopError(f"unknown merchant {merchant!r}")
        base = self.real_url if merchant in self.real_merchants else self.base_url
        try:
            async with Client(f"{base}/{merchant}/mcp", read_timeout_seconds=self.timeout + 15) as client:
                result = await client.call_tool(tool, args)
        except ShopError:
            raise
        except Exception as exc:  # network, protocol, timeout
            raise ShopError(f"{merchant}: {type(exc).__name__}") from exc
        return _unwrap(result)

    async def search(self, merchant: str, query: str, category: str | None, limit: int) -> Any:
        args: dict[str, Any] = {"query": query, "limit": limit}
        if category:
            args["category"] = category
        data = await self._call(merchant, "search_products", args)
        return data.get("products") if isinstance(data, dict) else data

    async def get_product(self, merchant: str, sku: str) -> Any:
        data = await self._call(merchant, "get_product", {"sku": sku})
        return data.get("product") if isinstance(data, dict) and "product" in data else data

    async def create_checkout(self, merchant: str, items: list[dict[str, Any]],
                              delivery: dict[str, Any] | None = None) -> Any:
        """`delivery`: where to send it, from the signed mandate. The shop keeps it on the cart."""
        args: dict[str, Any] = {"items": items} | ({"delivery": delivery} if delivery else {})
        data = await self._call(merchant, "create_checkout", args)
        return data.get("checkout") if isinstance(data, dict) and "checkout" in data else data

    async def get_checkout(self, merchant: str, checkout_id: str) -> Any:
        data = await self._call(merchant, "get_checkout", {"checkout_id": checkout_id})
        return data.get("checkout") if isinstance(data, dict) and "checkout" in data else data

    async def lookup(self, merchant: str, url: str) -> Any:
        """A real shop reads one of its product pages (services/realshops)."""
        if merchant not in self.real_merchants:
            raise ShopError(f"{merchant} is not a real shop")
        data = await self._call(merchant, "lookup", {"url": url})
        return data.get("product") if isinstance(data, dict) and "product" in data else data

    # Demo-only controls (plain HTTP, not MCP; reachable only from the merchant network)

    async def admin_set_price(self, merchant: str, sku: str, unit_price: int) -> None:
        if merchant not in self.test_merchants:
            raise ShopError("prices can be changed only in the test shops")
        async with httpx.AsyncClient(timeout=self.timeout) as c:
            r = await c.post(f"{self.base_url}/admin/{merchant}/price",
                             json={"sku": sku, "unit_price": unit_price},
                             headers={"Authorization": f"Bearer {self.admin_token}"})
        if r.status_code != 200:
            raise ShopError(f"admin_set_price failed: {r.status_code}")

    async def admin_reset(self) -> None:
        async with httpx.AsyncClient(timeout=self.timeout) as c:
            r = await c.post(f"{self.base_url}/admin/reset", headers={"Authorization": f"Bearer {self.admin_token}"})
        if r.status_code != 200:
            raise ShopError(f"admin_reset failed: {r.status_code}")
