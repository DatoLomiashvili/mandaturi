"""Reading real shops' product pages, against pages kept here (no network in tests)."""

from __future__ import annotations

import json
import os

import httpx
import pytest

os.environ["REALSHOPS_SKIP_AUTOAPP"] = "1"
from app.server import CartItem, ShopPageError, build_app, classify, normalise, read_product  # noqa: E402


def page(product: dict, crumbs: list[str] | None = None) -> str:
    blocks = [json.dumps({"@context": "https://schema.org", "@type": "Product"} | product)]
    if crumbs:
        blocks.append(json.dumps({"@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": i, "name": n} for i, n in enumerate(crumbs)]}))
    return "<html><head>" + "".join(f'<script type="application/ld+json">{b}</script>' for b in blocks) + "</head></html>"


HUB = page({"name": "Anker USB-C Hub 5-in-1", "brand": "Anker",
            "offers": {"@type": "Offer", "price": 89, "priceCurrency": "GEL", "availability": "https://schema.org/InStock"}})
URL = "https://zoommer.ge/en/it/anker-usb-c-hub-5-in-1-p55835"


def test_reads_name_price_and_stock_from_the_shops_own_product_data():
    p = read_product("zoommer", URL, HUB)
    assert (p["title"], p["unit_price"], p["stock"], p["category"], p["link"]) == (
        "Anker USB-C Hub 5-in-1", 8_900, 10, "accessories", URL)
    out = read_product("ee", "https://ee.ge/en/tablets/galaxy-tab-a9-p4641", page({"name": "Galaxy Tab A9", "offers": [
        {"price": "109.99", "priceCurrency": "GEL", "availability": "https://schema.org/OutOfStock"}]}))
    assert out["unit_price"] == 10_999 and out["stock"] == 0 and out["category"] == "computers"
    agg = read_product("mymarket", "https://mymarket.ge/product/x-1/", page(
        {"name": "ელექტრო დამაგრძელებელი", "offers": {"@type": "AggregateOffer", "lowPrice": "35.00"}}))
    assert agg["unit_price"] == 3_500 and agg["category"] == "tools"


def test_a_placeholder_price_a_foreign_currency_or_no_product_data_is_refused():
    with pytest.raises(ShopPageError):  # alta.ge shows 1 ₾ on a product it no longer prices
        read_product("alta", "https://alta.ge/x-p36", page({"name": "Logitech M180", "offers": {"price": 1}}))
    with pytest.raises(ShopPageError):
        read_product("zoommer", URL, page({"name": "x", "offers": {"price": 10, "priceCurrency": "USD"}}))
    with pytest.raises(ShopPageError):
        read_product("zoommer", URL, "<html>no data</html>")


def test_only_this_shops_product_pages_are_opened():
    assert normalise("zoommer", "https://www.zoommer.ge/en/x-p1?utm=1#top") == "https://www.zoommer.ge/en/x-p1"
    for bad in ("https://zoommer.ge.evil.com/x", "https://alta.ge/x", "ftp://zoommer.ge/x", "https://zoommer.ge/cart"):
        with pytest.raises(ShopPageError):
            normalise("zoommer", bad)


def test_categories_come_from_the_shops_own_words():
    assert classify("", "Home / Refrigerators", "", "Hisense RD32") == "appliances"
    assert classify("", "", "", "Vodka / Beluga 40% / 0.5 l", kind="groceries") == "drinks"
    assert classify("", "", "", "Something unusual", kind="marketplace") == "other"


async def test_cart_reads_the_price_again_before_paying(tmp_path):
    prices = {"value": 89}
    calls = []

    def shop(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        assert request.headers["user-agent"].startswith("MandaturiDemo")
        return httpx.Response(200, text=page({"name": "Anker USB-C Hub", "offers": {"price": prices["value"], "priceCurrency": "GEL"}}))

    _, shops = build_app(tmp_path, transport=httpx.MockTransport(shop))
    z = shops["zoommer"]
    z.reader.locks  # one lock per shop
    p = await z.lookup(URL + "?ref=ad")
    co = await z.create_checkout([CartItem(sku=p["sku"], quantity=2)])
    assert co["total"] == 17_800 and co["lines"][0]["title"] == "Anker USB-C Hub"
    prices["value"] = 99
    z.reader.cache.clear()
    again = await z.get_checkout(co["checkout_id"])
    assert again["total"] == 19_800  # the shop's new price shows, so control sees a changed cart
    assert all("?" not in c for c in calls)
    assert json.loads((tmp_path / "registry.json").read_text())[p["sku"]] == URL
    with pytest.raises(ShopPageError):  # another shop's product is not this shop's
        await shops["alta"].product(p["sku"])
