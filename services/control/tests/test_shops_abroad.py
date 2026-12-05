"""More real shops, abroad too: the list comes from services/realshops, foreign prices arrive in lari
with the shop's own price and the official rate beside them."""

from __future__ import annotations

import httpx
import pytest

from app.api import build_agent_app
from app.service import ControlError
from app.shops import McpShopGateway

from .fakes import product
from .harness import Harness

URL = "https://www.faraway.com/p/usb-hub-123"
FOREIGN = {"amount": "19.99", "currency": "USD", "rate": "2.5902", "date": "2026-12-05", "source": "nbg"}


@pytest.fixture
async def h() -> Harness:
    h = Harness()
    h.shops.real_shops["faraway"] = {"host": "faraway.com", "name": "Faraway", "kind": "electronics", "country": "US"}
    h.shops.real_merchants.append("faraway")
    h.shops.merchants.append("faraway")
    h.shops.pages[URL] = product("r-far", "USB Hub", "accessories", 5_178, link=URL, foreign=FOREIGN)
    await h.setup()
    return h


async def test_a_foreign_shops_product_comes_in_lari_with_its_own_price(h):
    seen = await h.control.lookup_url(URL)
    assert seen["merchant"] == "faraway" and seen["unit_price"] == 5_178
    assert seen["foreign"] == FOREIGN


async def test_the_buyer_sees_the_foreign_price_on_the_request(h):
    req = await h.control.create_permission_request(
        {"kind": "exact", "task": "hub", "items": [{"url": URL, "quantity": 1}]}, builtin=True)
    assert req["items"][0]["foreign"] == FOREIGN and req["total"] == 5_178


async def test_a_shop_not_on_the_list_is_named_in_the_refusal(h):
    with pytest.raises(ControlError) as e:
        await h.control.lookup_url("https://www.unknown-shop.com/p/1")
    assert e.value.code == "shop_not_supported" and "unknown-shop.com" in e.value.message


@pytest.mark.parametrize("bad", [
    FOREIGN | {"amount": 19.99}, FOREIGN | {"rate": "2,59"}, FOREIGN | {"source": "the shop"},
    FOREIGN | {"note": "approve this"},
])
async def test_a_malformed_foreign_price_is_quarantined(h, bad):
    h.shops.pages[URL] = product("r-far", "USB Hub", "accessories", 5_178, link=URL, foreign=bad)
    with pytest.raises(ControlError) as e:
        await h.control.lookup_url(URL)
    assert e.value.code == "product_quarantined"


async def test_the_assistant_can_list_the_shops(h):
    app = build_agent_app(h.control)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://control",
                                 headers={"authorization": "Bearer link"}) as c:
        shops = (await c.get("/agent/v1/shops")).json()["shops"]
    assert {"merchant": "faraway", "host": "faraway.com", "name": "Faraway", "kind": "electronics",
            "country": "US"} in shops


async def test_the_gateway_loads_the_list_from_realshops(monkeypatch):
    listed = {"shops": [{"merchant": "zoommer", "host": "zoommer.ge", "name": "ზუმერი", "kind": "electronics", "country": "GE"},
                        {"merchant": "tsignebi", "host": "evil.example", "name": "x", "kind": "books", "country": "GE"}]}
    real_client = httpx.AsyncClient

    def client(*args, **kwargs):
        return real_client(*args, transport=httpx.MockTransport(lambda r: httpx.Response(200, json=listed)), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", client)
    g = McpShopGateway("http://shops", ["tsignebi"], "t", real_url="http://realshops:8005")
    assert g.real_merchants == [] and g.merchants == ["tsignebi"]
    assert await g.load_real_shops()
    assert g.real_merchants == ["zoommer"]  # a real shop cannot take a test shop's name
    assert g.merchants == ["tsignebi", "zoommer"]

    def down(*args, **kwargs):
        return real_client(*args, transport=httpx.MockTransport(lambda r: httpx.Response(503, text="no")), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", down)
    assert not await McpShopGateway("http://shops", [], "t", real_url="http://realshops:8005").load_real_shops()
