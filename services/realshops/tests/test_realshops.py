"""Reading real shops' product pages, against pages kept here (no network in tests)."""

from __future__ import annotations

import json
import os
from decimal import Decimal

import httpx
import pytest

os.environ["REALSHOPS_SKIP_AUTOAPP"] = "1"
from app.server import (  # noqa: E402
    SHOPS, CartItem, FxRates, NeedRates, ShopPageError, build_app, classify, normalise, parse_robots, read_product,
)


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
    agg = read_product("extra", "https://extra.ge/product/x-1/", page(
        {"name": "ელექტრო დამაგრძელებელი", "offers": {"@type": "AggregateOffer", "lowPrice": "35.00"}}))
    assert agg["unit_price"] == 3_500 and agg["category"] == "tools"


def alta_page(schema_availability: str | None, page_availability: str | None) -> str:
    """alta.ge's shape: JSON-LD, then the page's own state for the product it shows (and related ones)."""
    offer = {"price": 899, "priceCurrency": "GEL"} | (
        {"availability": schema_availability} if schema_availability else {})
    state = "" if page_availability is None else (
        '<script id="__NEXT_DATA__">{"related":[{"availability":true}],"initialSharePageData":'
        f'{{"categoryName":"Tablet Computer","availability":{page_availability},"price":899}}}}</script>')
    return page({"name": "Lenovo Idea Tab pro 12.7\" 8/128GB Luna Grey", "offers": offer}).replace(
        "</head>", state + "</head>")


def test_sold_out_on_the_page_is_sold_out_even_if_the_json_ld_says_in_stock():
    alta = "https://alta.ge/en/tabi/lenovo-idea-tab-pro-12-7-8-128gb-luna-grey-p44501"
    in_ld = "http://schema.org/InStock"
    assert read_product("alta", alta, alta_page(in_ld, "false"))["stock"] == 0  # what alta.ge served 2026-12-05
    assert read_product("alta", alta, alta_page(in_ld, "true"))["stock"] == 10
    assert read_product("alta", alta, alta_page(in_ld, None))["stock"] == 10  # no page state: JSON-LD alone
    assert read_product("alta", alta, alta_page("http://schema.org/OutOfStock", "true"))["stock"] == 0


def test_no_word_on_availability_or_not_orderable_today_is_not_in_stock():
    for availability in (None, "https://schema.org/PreOrder", "https://schema.org/BackOrder",
                         "https://schema.org/SoldOut", "https://schema.org/InStockButNotReally"):
        offer = {"price": 89, "priceCurrency": "GEL"} | ({"availability": availability} if availability else {})
        assert read_product("zoommer", URL, page({"name": "Anker USB-C Hub", "offers": offer}))["stock"] == 0
    for availability in ("InStock", "https://schema.org/LimitedAvailability", "http://schema.org/OnlineOnly"):
        offer = {"price": 89, "priceCurrency": "GEL", "availability": availability}
        assert read_product("zoommer", URL, page({"name": "Anker USB-C Hub", "offers": offer}))["stock"] == 10


def test_a_placeholder_price_or_no_product_data_is_refused():
    with pytest.raises(ShopPageError):  # alta.ge shows 1 ₾ on a product it no longer prices
        read_product("alta", "https://alta.ge/x-p36", page({"name": "Logitech M180", "offers": {"price": 1}}))
    with pytest.raises(ShopPageError):
        read_product("zoommer", URL, "<html>no data</html>")


RATES = FxRates("2026-12-05", {"USD": Decimal("2.5902"), "EUR": Decimal("2.7966"), "CNY": Decimal("0.38839")})


@pytest.fixture
def abroad(monkeypatch):
    """An international shop, added for the test the way one is added to SHOPS."""
    monkeypatch.setitem(SHOPS, "faraway", {"host": "faraway.com", "name": "Faraway", "kind": "electronics",
                                          "country": "US", "min_price": 100})
    return "https://www.faraway.com/p/usb-hub-123"


def test_a_foreign_price_becomes_lari_at_the_official_rate(abroad):
    pg = page({"name": "USB Hub", "offers": {"price": "19.99", "priceCurrency": "USD", "availability": "InStock"}})
    with pytest.raises(NeedRates):  # the reader fetches the day's rates and reads again
        read_product("faraway", abroad, pg)
    p = read_product("faraway", abroad, pg, RATES)
    assert p["unit_price"] == 5178  # 19.99 × 2.5902 = 51.778 ₾, rounded to the tetri
    assert p["currency"] == "GEL"
    assert p["foreign"] == {"amount": "19.99", "currency": "USD", "rate": "2.5902", "date": "2026-12-05", "source": "nbg"}
    cny = read_product("faraway", abroad, page({"name": "Hub", "offers": {"price": 100, "priceCurrency": "CNY"}}), RATES)
    assert cny["unit_price"] == 3884 and cny["foreign"]["rate"] == "0.38839"


def test_a_foreign_price_without_a_known_currency_is_refused(abroad):
    with pytest.raises(ShopPageError, match="which currency"):  # abroad, a bare number says nothing
        read_product("faraway", abroad, page({"name": "Hub", "offers": {"price": 20}}), RATES)
    with pytest.raises(ShopPageError, match="does not quote"):
        read_product("faraway", abroad, page({"name": "Hub", "offers": {"price": 20, "priceCurrency": "XYZ"}}), RATES)
    # a Georgian shop that leaves the currency out means lari, as it always did
    assert read_product("zoommer", URL, page({"name": "Hub", "offers": {"price": 20}}))["unit_price"] == 2000


def test_robots_rules_wildcards_anchors_and_the_longest_match():
    rules = parse_robots("""
User-agent: *
Disallow: /search
Disallow: /*?sort=
Disallow: /*.pdf$
Allow: /search/help
Crawl-delay: 3

User-agent: OtherBot
Disallow: /
""")
    assert rules.allows("/p/usb-hub") and rules.allows("/search/help") and rules.allows("/a.pdf?x=1")
    assert not rules.allows("/search?q=hub") and not rules.allows("/list?sort=price") and not rules.allows("/a.pdf")
    assert rules.delay == 3
    mine = parse_robots("User-agent: *\nAllow: /\n\nUser-agent: MandaturiDemo\nDisallow: /p/\n")
    assert not mine.allows("/p/1") and mine.allows("/about")  # a group naming us wins over *
    tie = parse_robots("User-agent: *\nDisallow: /p\nAllow: /p\n")
    assert tie.allows("/p/1")  # same length: allow wins


def robots_site(robots: tuple[int, str], pages: dict[str, httpx.Response], calls: list[str]):
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == "/robots.txt":
            return httpx.Response(robots[0], text=robots[1])
        return pages.get(request.url.path) or httpx.Response(404)
    return httpx.MockTransport(handler)


async def test_a_page_robots_disallows_is_never_opened(abroad, tmp_path):
    calls: list[str] = []
    _, shops = build_app(tmp_path, transport=robots_site((200, "User-agent: *\nDisallow: /p/\n"), {}, calls))
    with pytest.raises(ShopPageError, match="robots.txt does not allow"):
        await shops["faraway"].lookup(abroad)
    assert calls == ["/robots.txt"]


async def test_robots_that_refuse_or_fail_mean_nothing_is_read_and_a_missing_one_allows(abroad, tmp_path):
    good = {"/p/usb-hub-123": httpx.Response(200, text=page({"name": "Hub", "offers": {"price": 50, "priceCurrency": "GEL",
                                                                                         "availability": "InStock"}}))}
    for status in (403, 503):
        calls: list[str] = []
        _, shops = build_app(tmp_path, transport=robots_site((status, ""), good, calls))
        with pytest.raises(ShopPageError):
            await shops["faraway"].lookup(abroad)
        assert calls == ["/robots.txt"]
    calls = []
    _, shops = build_app(tmp_path, transport=robots_site((404, ""), good, calls))
    assert (await shops["faraway"].lookup(abroad))["unit_price"] == 5000


async def test_every_redirect_is_checked_like_the_first_page(abroad, tmp_path):
    calls: list[str] = []
    pages = {"/p/usb-hub-123": httpx.Response(301, headers={"location": "/private/hub"})}
    _, shops = build_app(tmp_path, transport=robots_site((200, "User-agent: *\nDisallow: /private\n"), pages, calls))
    with pytest.raises(ShopPageError, match="robots.txt does not allow"):
        await shops["faraway"].lookup(abroad)
    assert "/private/hub" not in calls
    pages = {"/p/usb-hub-123": httpx.Response(302, headers={"location": "https://evil.example/p"})}
    _, shops = build_app(tmp_path, transport=robots_site((404, ""), pages, []))
    with pytest.raises(ShopPageError, match="another site"):
        await shops["faraway"].lookup(abroad)


async def test_the_reader_fetches_the_national_banks_rates_for_a_foreign_price(abroad, tmp_path):
    nbg = [{"date": "2026-12-05T00:00:00.000Z", "currencies": [
        {"code": "USD", "quantity": 1, "rate": 2.5902}, {"code": "JPY", "quantity": 100, "rate": 1.6081}]}]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "nbg.gov.ge":
            return httpx.Response(200, json=nbg)
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, text=page({"name": "Hub", "offers": {"price": 19.99, "priceCurrency": "USD",
                                                                          "availability": "InStock"}}))

    _, shops = build_app(tmp_path, transport=httpx.MockTransport(handler))
    p = await shops["faraway"].lookup(abroad)
    assert p["unit_price"] == 5178 and p["foreign"]["currency"] == "USD"
    assert shops["faraway"].reader.fx[1].per_unit["JPY"] == Decimal("0.016081")  # per ONE yen


async def test_the_shop_list_is_served_for_control(tmp_path):
    app, _ = build_app(tmp_path, transport=httpx.MockTransport(lambda r: httpx.Response(404)))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://realshops:8005") as c:
        shops = (await c.get("/shops")).json()["shops"]
    zoommer = next(s for s in shops if s["merchant"] == "zoommer")
    assert zoommer == {"merchant": "zoommer", "host": "zoommer.ge", "name": "ზუმერი", "kind": "electronics", "country": "GE"}
    assert all(s["name"] and s["country"] and s["host"] for s in shops)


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
    prices = {"value": 89, "availability": "https://schema.org/InStock"}
    calls = []

    def shop(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        assert request.headers["user-agent"].startswith("MandaturiDemo")
        return httpx.Response(200, text=page({"name": "Anker USB-C Hub", "offers": {
            "price": prices["value"], "priceCurrency": "GEL", "availability": prices["availability"]}}))

    _, shops = build_app(tmp_path, transport=httpx.MockTransport(shop))
    z = shops["zoommer"]
    z.reader.locks  # one lock per shop
    p = await z.lookup(URL + "?ref=ad")
    to = {"label": "აშშ საწყობი", "recipient": "Nino", "phone": "+995555123456", "country": "US",
          "city": "Wilmington", "line1": "100 Carrier Way", "line2": "Suite GE-1", "postal_code": "19801"}
    co = await z.create_checkout([CartItem(sku=p["sku"], quantity=2)], to)
    assert co["total"] == 17_800 and co["lines"][0]["title"] == "Anker USB-C Hub"
    assert co["delivery"] == to
    prices["value"] = 99
    z.reader.cache.clear()
    again = await z.get_checkout(co["checkout_id"])
    assert again["total"] == 19_800  # the shop's new price shows, so control sees a changed cart
    assert again["delivery"] == to
    prices["availability"] = "https://schema.org/OutOfStock"
    z.reader.cache.clear()
    with pytest.raises(ShopPageError, match="out of stock"):  # sold out after the cart was made: no payment
        await z.get_checkout(co["checkout_id"])
    assert all("?" not in c for c in calls)
    assert json.loads((tmp_path / "registry.json").read_text())[p["sku"]] == URL
    with pytest.raises(ShopPageError):  # another shop's product is not this shop's
        await shops["alta"].product(p["sku"])


def test_a_variant_page_gives_the_variant_in_the_link():
    group = {"@context": "https://schema.org", "@type": "ProductGroup", "name": "CeraVe Cream", "hasVariant": [
        {"@type": "Product", "sku": "11798691", "name": "CeraVe Cream 454g",
         "offers": {"price": "17.50", "priceCurrency": "GBP", "availability": "InStock"}},
        {"@type": "Product", "sku": "11798693", "name": "CeraVe Cream 177ml",
         "offers": {"price": "12.00", "priceCurrency": "GBP", "availability": "OutOfStock"}}]}
    html_page = f'<script type="application/ld+json">{json.dumps(group)}</script>'
    url = "https://www.lookfantastic.com/p/cerave-cream-177ml/11798693/"
    p = read_product("lookfantastic", url, html_page, FxRates("2026-12-05", {"GBP": Decimal("3.3489")}))
    assert p["title"] == "CeraVe Cream 177ml" and p["foreign"]["amount"] == "12.00" and p["stock"] == 0


def test_shops_that_write_product_data_their_own_way():
    # domino.com.ge: @type as a full URL
    domino = '<script type="application/ld+json">' + json.dumps({"@type": "http://schema.org/Product", "name": "Bosch GSR 120-LI",
        "offers": {"price": "275", "priceCurrency": "GEL", "availability": "http://schema.org/InStock"}}) + "</script>"
    assert read_product("domino", "https://www.domino.com.ge/products/x/", domino)["unit_price"] == 27_500
    # pcshop.ge (WooCommerce): the price only in priceSpecification
    pc = page({"name": "Gladius 5", "offers": [{"priceSpecification": [{"price": "2599.00", "priceCurrency": "GEL"}],
                                               "priceCurrency": "GEL", "availability": "InStock"}]})
    assert read_product("pcshop", "https://pcshop.ge/shop/gladius-5/", pc)["unit_price"] == 259_900
    # megatechnica.ge: JSON-LD has the list price and no name; og:title has the sale price
    mt = ('<meta property="og:title" content="Samsung Galaxy A27 5G SM-A276BZKDCAU - 809 ლარი | მეგატექნიკა"/>'
          + page({"name": "", "offers": {"price": 959, "priceCurrency": "GEL", "availability": "InStock"}}))
    got = read_product("megatechnica", "https://www.megatechnica.ge/ka/product/8918/x", mt)
    assert got["unit_price"] == 80_900 and got["title"] == "Samsung Galaxy A27 5G SM-A276BZKDCAU"
    # kontakt.ge: the shop's name after the title
    kt = page({"name": "iPhone 17 256GB White | Kontakt.ge", "offers": {"price": "3199.99", "priceCurrency": "GEL",
                                                                       "availability": "InStock"}})
    assert read_product("kontakt", "https://kontakt.ge/en/iphone-17-256gb-white", kt)["title"] == "iPhone 17 256GB White"
    assert classify("", "", "", "BILLY Bookcase, white", kind="furniture") == "furniture"


def test_a_shop_whose_links_need_the_product_id_keeps_only_that():
    url = "https://pharmadepot.ge/ka/details/hair-care/shampoo/x?utm_source=fb&product=128507&evil=<x>"
    assert normalise("pharmadepot", url) == "https://pharmadepot.ge/ka/details/hair-care/shampoo/x?product=128507"
    assert normalise("zoommer", "https://zoommer.ge/x-p1?product=1") == "https://zoommer.ge/x-p1"


def test_all_is_not_cheese():
    name = "მედიქუბი - Collagen Triple 4.0 სახის კრემი ყველა ტიპის კანის 50მლ"
    assert classify("", "მთავარი სახის მოვლა სახის კრემები", "", name, kind="pharmacy") == "hygiene"
    assert classify("", "", "", "სულგუნი ყველი 1 კგ", kind="groceries") == "groceries"
