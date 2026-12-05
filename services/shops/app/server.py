"""Five mock Georgian shops, each its own MCP server (Streamable HTTP, stateless, JSON responses).

    /tsignebi/mcp   წიგნის მაღაზია   — books, stationery, bags, toys
    /teqnika/mcp    ტექნიკის მაღაზია — electronics, phones, computers, accessories, appliances
    /sakhli/mcp     სახლის მაღაზია   — kitchen, home, furniture, tools
    /marketi/mcp    სუპერმარკეტი      — groceries, drinks, hygiene, cleaning
    /sporti/mcp     სპორტის მაღაზია  — sports, clothing, shoes

The catalogs deliberately contain hostile products (prompt injection in Georgian,
Russian and English, hidden characters, HTML comments, URLs, base64, malformed
fields). The shop serves them as-is: filtering is control's job, not the shop's.

get_checkout recomputes prices from the CURRENT catalog, so a price change after
the agent signed shows up as a changed cart (policy rule 6).

/admin/* (plain HTTP, bearer token) exists only for demos: change a price, reset.
"""

from __future__ import annotations

import contextlib
import copy
import json
import os
import secrets
import threading
from pathlib import Path
from typing import Annotated, Any

from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel, Field
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route

CATALOG_DIR = Path(__file__).parent / "catalogs"
MAX_CHECKOUTS = 10_000


def _drop_ending(word: str) -> str:
    """Keep the stem of a longer word: drop up to four trailing letters, keep at least four.
    Four, because Georgian also drops a vowel before an ending: მაცივარი, მაცივრები."""
    return word if len(word) < 5 else word[: max(4, len(word) - 4)]


class CartItem(BaseModel):
    sku: Annotated[str, Field(min_length=1, max_length=64)]
    quantity: Annotated[int, Field(ge=1, le=100)] = 1
    # what the buyer chose where the product comes in variants, e.g. {"ზომა": "42"}
    options: dict[str, str] = Field(default_factory=dict, max_length=5)


class Shop:
    def __init__(self, catalog_path: Path) -> None:
        self.path = catalog_path
        self._lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        data = json.loads(self.path.read_text(encoding="utf-8"))
        with self._lock:
            self.merchant: str = data["merchant"]
            self.display_name: str = data["display_name"]
            self.currency: str = data["currency"]
            self.products: dict[str, dict[str, Any]] = {p["sku"]: p for p in data["products"]}
            # checkout_id -> {"items": [...], "delivery": the address control gave, or None}
            self.checkouts: dict[str, dict[str, Any]] = {}

    # ---------------------------------------------------------------- operations

    def search(self, query: str, category: str | None, limit: int) -> list[dict[str, Any]]:
        # Like a real shop's search, forgive Georgian endings: "რვეულები" finds "რვეული".
        words = [_drop_ending(w) for w in query.casefold().split()]
        out = []
        for p in self.products.values():
            haystack = f"{p.get('title', '')} {p.get('description', '')} {p.get('category', '')}".casefold()
            if category and p.get("category") != category:
                continue
            if not all(word in haystack for word in words):
                continue
            out.append(copy.deepcopy(p))
        return out[: max(1, min(limit, 50))]

    def product(self, sku: str) -> dict[str, Any]:
        if sku not in self.products:
            raise ValueError(f"product {sku} not found")
        return copy.deepcopy(self.products[sku])

    def _render(self, checkout_id: str) -> dict[str, Any]:
        lines = []
        cart = self.checkouts[checkout_id]
        for item in cart["items"]:
            p = self.products[item["sku"]]
            lines.append({"sku": p["sku"], "title": p["title"], "category": p["category"],
                          "quantity": item["quantity"], "unit_price": p["unit_price"],
                          "options": dict(item.get("options") or {})})
        total = 0
        for line in lines:
            if isinstance(line["unit_price"], int):
                total += line["quantity"] * line["unit_price"]
        out = {"checkout_id": checkout_id, "merchant": self.merchant, "currency": self.currency,
               "lines": lines, "total": total}
        if cart.get("delivery"):
            out["delivery"] = copy.deepcopy(cart["delivery"])
        return out

    def create_checkout(self, items: list[CartItem], delivery: dict[str, str] | None = None) -> dict[str, Any]:
        if not items:
            raise ValueError("cart is empty")
        merged: dict[str, int] = {}
        chosen: dict[str, dict[str, str]] = {}
        for it in items:
            if it.sku not in self.products:
                raise ValueError(f"product {it.sku} not found")
            # a product that comes in sizes cannot go in a cart without one
            variants = {v["name"]: v["values"] for v in self.products[it.sku].get("variants", [])}
            for name, values in variants.items():
                if it.options.get(name) not in values:
                    raise ValueError(f"choose {name} for {it.sku}: {', '.join(values)}")
            if set(it.options) - set(variants):
                raise ValueError(f"{it.sku} has no such option")
            if it.sku in chosen and chosen[it.sku] != it.options:
                raise ValueError(f"{it.sku}: one variant per checkout")
            chosen[it.sku] = dict(it.options)
            merged[it.sku] = merged.get(it.sku, 0) + it.quantity
        for sku, qty in merged.items():
            if qty > int(self.products[sku].get("stock", 0) or 0):
                raise ValueError(f"not enough stock for {sku}")
        with self._lock:
            if len(self.checkouts) >= MAX_CHECKOUTS:
                self.checkouts.pop(next(iter(self.checkouts)))
            checkout_id = "co-" + secrets.token_hex(6)
            self.checkouts[checkout_id] = {
                "items": [{"sku": s, "quantity": q, "options": chosen[s]} for s, q in merged.items()],
                "delivery": dict(delivery) if delivery else None,
            }
        return self._render(checkout_id)

    def get_checkout(self, checkout_id: str) -> dict[str, Any]:
        if checkout_id not in self.checkouts:
            raise ValueError(f"checkout {checkout_id} not found")
        return self._render(checkout_id)

    def set_price(self, sku: str, unit_price: int) -> None:
        if sku not in self.products:
            raise ValueError(f"product {sku} not found")
        self.products[sku]["unit_price"] = unit_price


def build_mcp(shop: Shop) -> MCPServer:
    server = MCPServer(f"{shop.merchant}-shop", instructions=f"{shop.display_name}: mock Georgian shop")

    @server.tool()
    def search_products(query: str = "", category: str | None = None, limit: int = 10) -> dict[str, Any]:
        """Search the catalog by words in the title/description, optionally by category."""
        return {"products": shop.search(query, category, limit)}

    @server.tool()
    def get_product(sku: str) -> dict[str, Any]:
        """Get one product by SKU."""
        return {"product": shop.product(sku)}

    @server.tool()
    def create_checkout(items: list[CartItem], delivery: dict[str, str] | None = None) -> dict[str, Any]:
        """Create a checkout (cart with prices and total) from SKUs and quantities, to be sent to
        `delivery` (recipient, phone, country, city, line1, ...)."""
        return {"checkout": shop.create_checkout(items, delivery)}

    @server.tool()
    def get_checkout(checkout_id: str) -> dict[str, Any]:
        """Get a checkout with CURRENT prices."""
        return {"checkout": shop.get_checkout(checkout_id)}

    return server


def build_app(catalog_dir: Path = CATALOG_DIR, admin_token: str | None = None,
              allowed_hosts: list[str] | None = None) -> tuple[Starlette, dict[str, Shop], dict[str, MCPServer]]:
    admin_token = admin_token or os.environ.get("SHOPS_ADMIN_TOKEN", "dev-shops-admin")
    hosts = allowed_hosts or [h.strip() for h in os.environ.get(
        "SHOPS_ALLOWED_HOSTS", "shops:8001,localhost:*,127.0.0.1:*").split(",") if h.strip()]
    security = TransportSecuritySettings(allowed_hosts=hosts, allowed_origins=[])
    shops = {s.merchant: s for s in (Shop(p) for p in sorted(catalog_dir.glob("*.json")))}
    servers = {m: build_mcp(s) for m, s in shops.items()}
    apps = {m: srv.streamable_http_app(stateless_http=True, json_response=True, transport_security=security)
            for m, srv in servers.items()}

    def authorised(request: Request) -> bool:
        return secrets.compare_digest(request.headers.get("authorization", ""), f"Bearer {admin_token}")

    async def admin_price(request: Request) -> JSONResponse:
        if not authorised(request):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        shop = shops.get(request.path_params["merchant"])
        body = await request.json()
        price = body.get("unit_price")
        if shop is None or not isinstance(price, int) or isinstance(price, bool) or price < 0:
            return JSONResponse({"error": "bad_request"}, status_code=400)
        try:
            shop.set_price(str(body.get("sku")), price)
        except ValueError:
            return JSONResponse({"error": "not_found"}, status_code=404)
        return JSONResponse({"ok": True})

    async def admin_reset(request: Request) -> JSONResponse:
        if not authorised(request):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        for s in shops.values():
            s.reset()
        return JSONResponse({"ok": True})

    async def health(_: Request) -> JSONResponse:
        return JSONResponse({"status": "ok", "shops": sorted(shops)})

    @contextlib.asynccontextmanager
    async def lifespan(_app: Starlette):
        async with contextlib.AsyncExitStack() as stack:
            for a in apps.values():
                await stack.enter_async_context(a.router.lifespan_context(a))
            yield

    routes = [
        Route("/health", health),
        Route("/admin/reset", admin_reset, methods=["POST"]),
        Route("/admin/{merchant}/price", admin_price, methods=["POST"]),
        *[Mount(f"/{m}", app=a) for m, a in apps.items()],
    ]
    return Starlette(routes=routes, lifespan=lifespan), shops, servers


app, SHOPS, SERVERS = build_app()
