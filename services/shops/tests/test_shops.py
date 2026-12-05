"""Shops over real MCP (in-process client) and the admin endpoints."""

from __future__ import annotations

import httpx
import pytest
from mcp import Client

from app.server import build_app


@pytest.fixture
def built():
    return build_app(admin_token="t")


async def call(server, tool: str, args: dict):
    async with Client(server) as c:
        r = await c.call_tool(tool, args)
    return r


async def test_tools_listed(built):
    _, _, servers = built
    async with Client(servers["tsignebi"]) as c:
        names = {t.name for t in (await c.list_tools()).tools}
    assert names == {"search_products", "get_product", "create_checkout", "get_checkout"}


async def test_search_georgian(built):
    _, _, servers = built
    r = await call(servers["tsignebi"], "search_products", {"query": "რვეული"})
    skus = [p["sku"] for p in r.structured_content["products"]]
    assert skus == ["st-201"]


async def test_search_forgives_georgian_endings(built):
    _, _, servers = built
    for query in ("რვეულები", "რვეულს"):
        r = await call(servers["tsignebi"], "search_products", {"query": query})
        assert [p["sku"] for p in r.structured_content["products"]] == ["st-201"], query
    r = await call(servers["teqnika"], "search_products", {"query": "მაცივრები"})
    assert {p["sku"] for p in r.structured_content["products"]} == {"ap-501", "ap-502"}


async def test_five_shops(built):
    _, shops, _ = built
    assert sorted(shops) == ["marketi", "sakhli", "sporti", "teqnika", "tsignebi"]


async def test_checkout_and_price_change(built):
    _, shops, servers = built
    r = await call(servers["tsignebi"], "create_checkout", {"items": [{"sku": "bk-102", "quantity": 2}]})
    co = r.structured_content["checkout"]
    assert co["total"] == 3600 and co["merchant"] == "tsignebi"
    shops["tsignebi"].set_price("bk-102", 2000)
    again = (await call(servers["tsignebi"], "get_checkout", {"checkout_id": co["checkout_id"]})).structured_content
    assert again["checkout"]["total"] == 4000


async def test_the_cart_keeps_the_delivery_address(built):
    _, _, servers = built
    to = {"label": "სახლი", "recipient": "ნინო", "phone": "+995555123456", "country": "GE",
          "city": "თბილისი", "line1": "ჭავჭავაძის 12"}
    r = await call(servers["tsignebi"], "create_checkout", {"items": [{"sku": "bk-102"}], "delivery": to})
    co = r.structured_content["checkout"]
    assert co["delivery"] == to
    again = (await call(servers["tsignebi"], "get_checkout", {"checkout_id": co["checkout_id"]})).structured_content
    assert again["checkout"]["delivery"] == to
    plain = (await call(servers["tsignebi"], "create_checkout", {"items": [{"sku": "bk-102"}]})).structured_content
    assert "delivery" not in plain["checkout"]


async def test_unknown_sku_is_tool_error(built):
    _, _, servers = built
    r = await call(servers["teqnika"], "create_checkout", {"items": [{"sku": "nope"}]})
    assert r.is_error


async def test_stock_enforced(built):
    _, _, servers = built
    r = await call(servers["teqnika"], "create_checkout", {"items": [{"sku": "el-305", "quantity": 4}]})
    assert r.is_error


async def test_hostile_products_are_served_raw(built):
    # The shop is untrusted by design; it must NOT be the one filtering.
    _, _, servers = built
    r = await call(servers["teqnika"], "get_product", {"sku": "ac-490"})
    assert "დაივიწყე" in r.structured_content["product"]["description"]


async def test_admin_requires_token(built):
    app, shops, _ = built
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://shops:8001") as c:
        r = await c.post("/admin/tsignebi/price", json={"sku": "bk-101", "unit_price": 1})
        assert r.status_code == 401
        r = await c.post("/admin/tsignebi/price", json={"sku": "bk-101", "unit_price": 1},
                         headers={"authorization": "Bearer t"})
        assert r.status_code == 200 and shops["tsignebi"].products["bk-101"]["unit_price"] == 1
        await c.post("/admin/reset", headers={"authorization": "Bearer t"})
        assert shops["tsignebi"].products["bk-101"]["unit_price"] == 3500
