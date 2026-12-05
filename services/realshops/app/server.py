"""Real shops, Georgian and international, read-only, as MCP servers with the same tools as the test shops.

The assistant (the user's Claude) finds products on the open web itself. When it wants one, it
gives Mandaturi the product's link; control asks this service to open that page and read what
the shop itself publishes for machines (schema.org Product data: name, price, availability;
for alta.ge also its own page state, whose JSON-LD can say InStock on a sold-out product).
That reading, not the assistant's word, is what the buyer sees and signs.

Only product pages of the shops below are opened, and only where the shop's robots.txt allows it
(read live, cached for a day; its Crawl-delay is kept). Search pages, carts and checkouts are never
touched. A price in another currency is converted to lari at the National Bank of Georgia's official
rate of the day; the shop's own price and the rate travel with the product, for the buyer to see.
Orders are SIMULATED: the cart and its price live here, the price is re-read from the shop when
control checks the cart before paying, and the money goes to the test bank. Nothing is bought.

    /{merchant}/mcp   tools: lookup(url), get_product(sku), search_products (always empty),
                      create_checkout(items), get_checkout(checkout_id)
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import gzip
import hashlib
import html
import json
import os
import re
import secrets
import threading
import time
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import parse_qsl, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

import httpx
from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel, Field
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route

USER_AGENT = "MandaturiDemo/0.1 (hackathon demo; read-only product lookup)"
ROBOTS_AGENT = "MandaturiDemo"  # the name robots.txt rules are matched against
NBG_RATES = "https://nbg.gov.ge/gw/api/ct/monetarypolicy/currencies/en/json"

# The one list of real shops; control, the bank app and the assistant all get it from here (/shops).
# merchant -> host (without www.), name (for the buyer), kind (decides the category when the page's own
# words do not), country. `min_price` (tetri, after conversion): lower is a placeholder, not a price.
# `delay`: seconds between requests, at least; a longer Crawl-delay in robots.txt wins.
SHOPS: dict[str, dict[str, Any]] = {
    "zoommer": {"host": "zoommer.ge", "name": "ზუმერი", "kind": "electronics", "country": "GE", "min_price": 200},
    "alta": {"host": "alta.ge", "name": "ალტა", "kind": "electronics", "country": "GE", "min_price": 200},
    "ee": {"host": "ee.ge", "name": "ელიტ ელექტრონიკსი", "kind": "electronics", "country": "GE", "min_price": 200},
    "extra": {"host": "extra.ge", "name": "ექსტრა", "kind": "marketplace", "country": "GE", "min_price": 1},
    # answered a plain reader with a Cloudflare challenge on 2026-12-05, likely a passing rate limit
    "mymarket": {"host": "mymarket.ge", "name": "მაიმარკეტი", "kind": "marketplace", "country": "GE", "min_price": 1},
    "europroduct": {"host": "europroduct.ge", "name": "ევროპროდუქტი", "kind": "groceries", "country": "GE", "min_price": 1},
    # added 2026-12-05 after a check of each: robots.txt allows product pages, the page itself carries
    # schema.org Product data with a price (no JavaScript needed), and it answers a plain reader
    "kontakt": {"host": "kontakt.ge", "name": "კონტაქტი", "kind": "electronics", "country": "GE", "min_price": 200},
    "megatechnica": {"host": "megatechnica.ge", "name": "მეგატექნიკა", "kind": "appliances", "country": "GE", "min_price": 200},
    "pcshop": {"host": "pcshop.ge", "name": "PCShop", "kind": "computers", "country": "GE", "min_price": 200},
    "gorgia": {"host": "gorgia.ge", "name": "გორგია", "kind": "home", "country": "GE", "min_price": 1},
    "domino": {"host": "domino.com.ge", "name": "დომინო", "kind": "home", "country": "GE", "min_price": 1},
    "biblusi": {"host": "biblusi.ge", "name": "ბიბლუსი", "kind": "books", "country": "GE", "min_price": 1},
    # their product links carry the product in the query (?product=128507); only that is kept
    "pharmadepot": {"host": "pharmadepot.ge", "name": "ფარმადეპო", "kind": "pharmacy", "country": "GE",
                    "min_price": 1, "query": ("product",)},
    "gpc": {"host": "gpc.ge", "name": "GPC", "kind": "pharmacy", "country": "GE", "min_price": 1, "query": ("product",)},
    # abroad: prices in the shop's currency (the link's locale decides it), converted at the NBG rate;
    # they ship within their own country, so a buyer here uses a transport company's warehouse (D52)
    "apple": {"host": "apple.com", "name": "Apple Store", "kind": "electronics", "country": "US", "min_price": 100},
    "ikea": {"host": "ikea.com", "name": "IKEA", "kind": "furniture", "country": "US", "min_price": 100},
    "lookfantastic": {"host": "lookfantastic.com", "name": "LOOKFANTASTIC", "kind": "beauty", "country": "GB", "min_price": 100},
}
# Checked 2026-12-05 and left out (try again later): decathlon.com (product pages answer a plain
# reader with 429); amazon.*, walmart.com, target.com,
# uniqlo.com, thomann.de, 2nabiji.ge, goodwill.ge, sulakauri.ge, palitral.ge, ultra.ge, metromart.ge
# (no schema.org Product with a price in the HTML); ebay.com, etsy.com, trendyol.com, shein.com,
# iherb.com, newegg.com, lego.com, temu.com, asos.com, zalando.de, hm.com, bestbuy.com, aversi.ge
# (turn automated readers away); aliexpress.com, banggood.com (redirect to a Russian site);
# ishop.ge (robots.txt disallows everything); nike.com (no availability on its product data).

PRICE_TTL = 60.0  # seconds a page reading is reused; control re-checks a cart right before paying
MAX_PAGE = 3_000_000


class ShopPageError(Exception):
    pass


# ---------------------------------------------------------------- categories

# Our fixed list (control's taxonomy). Words in the shop's own category, breadcrumbs, URL and
# title decide; English and Georgian (also in Latin letters, as shop URLs write it).
_CATEGORY_WORDS: list[tuple[str, tuple[str, ...]]] = [
    ("phones", ("smartphone", "mobile phone", "iphone", "ტელეფონ", "smartfon", "mobiluri", "telefon")),
    ("computers", ("laptop", "notebook", "computer", "monitor", "keyboard", "mouse", "tablet", "ipad", "ლეპტოპ",
                   "კომპიუტერ", "laptop", "kompiuter", "planshet", "monitor", "klaviatur", "tagv")),
    ("accessories", ("cable", "charger", "adapter", "case", "hub", "memory card", "power bank", "screen protector",
                     "aqsesuar", "kabel", "damten", "ქეის", "კაბელ", "დამტენ", "აქსესუარ")),
    ("appliances", ("fridge", "refrigerator", "washing", "microwave", "kettle", "vacuum", "iron", "oven", "dishwasher",
                    "air condition", "მაცივარ", "სარეცხი მანქანა", "მტვერსასრუტ", "ჩაიდან", "matsivar", "samzareulos",
                    "khorcsakep", "tsvrili-teqnika", "teqnika")),
    ("electronics", ("headphone", "earbud", "speaker", "watch", "camera", "tv", "television", "console", "drone",
                     "ყურსასმენ", "დინამიკ", "საათ", "კამერ", "ტელევიზორ", "qursasmen", "saat", "kamer", "televizor")),
    ("furniture", ("bookcase", "bookshelf", "book shelf")),  # before books: a bookcase is not a book
    ("books", ("book", "წიგნ", "wign", "tsign")),
    ("toys", ("toy", "lego", "puzzle", "სათამაშ", "satamash")),
    ("kitchen", ("pan", "pot", "plate", "knife", "cookware", "ჭურჭელ", "ქვაბ", "ტაფა", "churchel")),
    ("furniture", ("furniture", "chair", "table", "sofa", "bed", "shelf", "ავეჯ", "სკამ", "მაგიდ", "aveji")),
    ("home", ("pillow", "blanket", "towel", "curtain", "carpet", "decor", "ბალიშ", "პირსახოც", "ფარდა")),
    ("tools", ("drill", "hammer", "screwdriver", "tool", "extension cord", "ხელსაწყო", "ბურღ", "დამაგრძელებ", "damagrdzelebel",
               "mshenebloba", "remont")),
    ("drinks", ("vodka", "wine", "beer", "juice", "water", "soda", "lemonade", "whisky", "cognac", "drink", "სასმელ",
                "ღვინ", "წვენ", "წყალ", "არაყ")),
    ("hygiene", ("soap", "shampoo", "toothpaste", "deodorant", "hygiene", "moisturi", "lotion", "skin care", "skincare",
                 "face care", "საპონ", "შამპუნ", "პასტა", "კრემ", "სახის მოვლ", "კანის მოვლ")),
    ("cleaning", ("detergent", "cleaning", "dish soap", "sponge", "სარეცხი ფხვნილ", "დასუფთავ")),
    ("groceries", ("cheese", "milk", "bread", "chocolate", "coffee", "tea", "sugar", "rice", "pasta", "meat", "egg",
                   "snack", "candy", "ყველი", "ყველის", "ყველით", "ყველებ", "რძე", "პური", "შოკოლად", "ყავა", "ჩაი")),
    # ("ყველ" alone would also catch "ყველა", "all": a face cream "for all skin types" is not cheese)
    ("shoes", ("shoe", "sneaker", "boot", "sandal", "ფეხსაცმელ", "კედ", "ჩექმ", "fekhsacmel", "kedebi")),
    ("clothing", ("shirt", "jacket", "dress", "jeans", "trousers", "sock", "hoodie", "ტანსაცმელ", "მაისურ", "ქურთუკ",
                  "kurtuk", "maisur", "tansacmel")),
    ("sports", ("sport", "fitness", "yoga", "dumbbell", "bicycle", "ball", "სპორტ", "ფიტნეს", "ველოსიპედ", "fitnes")),
    ("bags", ("backpack", "bag", "suitcase", "ჩანთ", "chant")),
]


def _word_in(word: str, hay: str) -> bool:
    """A Latin word must start a word ("tv" is not in "chamrtveli"); Georgian stems may sit anywhere
    after the start of a word too, since endings vary, but not in the middle of another word."""
    return re.search(r"(?<![\w])" + re.escape(word), hay) is not None


def classify(*texts: str, kind: str = "") -> str:
    """The first category whose word appears in the shop's own words about the product."""
    hay = " ".join(t for t in texts if t).casefold().replace("-", " ").replace("/", " ")
    for category, words in _CATEGORY_WORDS:
        if any(_word_in(w, hay) for w in words):
            return category
    return _KIND_CATEGORY.get(kind, "other")


# a shop's kind -> the category for a product its own words do not place
_KIND_CATEGORY = {"groceries": "groceries", "electronics": "electronics", "books": "books", "home": "home",
                  "furniture": "furniture", "clothing": "clothing", "shoes": "shoes", "sports": "sports",
                  "toys": "toys", "tools": "tools", "computers": "computers", "appliances": "appliances",
                  "pharmacy": "hygiene",
                  "beauty": "hygiene"}


# ---------------------------------------------------------------- reading a product page


def _ld_products(page: str) -> tuple[list[dict[str, Any]], list[str]]:
    """schema.org Product objects and breadcrumb names from a page's JSON-LD."""
    products: list[dict[str, Any]] = []
    crumbs: list[str] = []
    for raw in re.findall(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', page, re.S | re.I):
        try:
            data = json.loads(raw.strip())
        except ValueError:
            continue
        stack: list[Any] = [data]
        while stack:
            x = stack.pop()
            if isinstance(x, list):
                stack.extend(x)
            elif isinstance(x, dict):
                types = x.get("@type")
                types = [str(t).rsplit("/", 1)[-1].rsplit(":", 1)[-1] for t in (types if isinstance(types, list) else [types])]
                if "Product" in types:
                    products.append(x)
                if "BreadcrumbList" in types:
                    for item in x.get("itemListElement") or []:
                        if not isinstance(item, dict):
                            continue
                        inner = item.get("item")
                        name = item.get("name") or (inner.get("name") if isinstance(inner, dict) else None)
                        if isinstance(name, str):
                            crumbs.append(name)
                stack.extend(v for v in x.values() if isinstance(v, (dict, list)))
    return products, crumbs


def _amount(value: Any) -> Decimal | None:
    """A price as the page writes it ("89", "1 299,99", 2.5), exactly: no floats."""
    if isinstance(value, bool) or value in (None, ""):
        return None
    try:
        amount = Decimal(str(value).replace(",", ".").replace(" ", "").replace("\u00a0", ""))
    except InvalidOperation:
        return None
    return amount if amount.is_finite() and amount > 0 else None


def _tetri(amount: Decimal) -> int:
    return int((amount * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


@dataclass(frozen=True)
class FxRates:
    """The National Bank of Georgia's official rates for one day: lari for ONE unit of each currency."""

    date: str
    per_unit: dict[str, Decimal]


class NeedRates(Exception):
    """The page's price is in another currency: read it again with the day's rates."""


# schema.org availability values a buyer can order today; anything else (OutOfStock, SoldOut,
# Discontinued, PreOrder, BackOrder...) is not a yes.
_ORDERABLE = ("InStock", "InStoreOnly", "OnlineOnly", "LimitedAvailability")


def _alta_stock(page: str) -> bool | None:
    """alta.ge's JSON-LD says InStock even on sold-out products (seen 2026-12-05 on p44501).
    The page's own data for the product it shows (not related products) has the real answer."""
    m = re.search(r'"initialSharePageData":\{[^{}]*?"availability":(true|false)', page)
    return None if m is None else m.group(1) == "true"


# merchant -> a reading of the shop's own page state, for shops whose JSON-LD is not enough
_SHOP_STOCK = {"alta": _alta_stock}


def in_stock(merchant: str, page: str, offer: dict[str, Any]) -> bool:
    """Every signal the page gives must say it can be ordered. No signal at all is not a yes."""
    signals: list[bool] = []
    schema = str(offer.get("availability") or "")
    if schema:
        signals.append(schema.rstrip("/").rsplit("/", 1)[-1] in _ORDERABLE)
    if (reader := _SHOP_STOCK.get(merchant)) is not None and (says := reader(page)) is not None:
        signals.append(says)
    return bool(signals) and all(signals)


def _pick(products: list[dict[str, Any]], url: str) -> dict[str, Any]:
    """The product the link is about. A page with variants (a ProductGroup: sizes, volumes) lists
    several; the one whose own id or link appears in the URL is the one the buyer chose."""
    tokens = set(re.findall(r"[A-Za-z0-9-]{4,}", url))
    for p in products:
        ids = [p.get(k) for k in ("sku", "productID", "mpn")] + [p.get("url")]
        if any(isinstance(i, (str, int)) and str(i) and (str(i) in tokens or str(i).rstrip("/") == url.rstrip("/"))
               for i in ids):
            return p
    return products[0]


def _offer_amount(offer: dict[str, Any]) -> Decimal | None:
    for key in ("price", "lowPrice"):
        if (amount := _amount(offer.get(key))) is not None:
            return amount
    spec = offer.get("priceSpecification")  # WooCommerce puts the price only here
    for s in spec if isinstance(spec, list) else [spec] if isinstance(spec, dict) else []:
        if isinstance(s, dict) and (amount := _amount(s.get("price"))) is not None:
            return amount
    return None


def _megatechnica_price(page: str) -> Decimal | None:
    """megatechnica.ge's JSON-LD gives the list price; the sale price is in its og:title, which is
    about the page's own product: "… - 809 ლარი | მეგატექნიკა"."""
    m = re.search(r'<meta[^>]+property="og:title"[^>]+content="[^"]*?-\s*([0-9][0-9 .,]*)\s*ლარი', page)
    return _amount(m.group(1)) if m else None


# merchant -> the price as the shop's own page states it, where its JSON-LD shows a higher list price
_SHOP_PRICE = {"megatechnica": _megatechnica_price}


def _clean_name(name: str, shop: dict[str, Any]) -> str:
    """Titles often end with the shop's name or a price: "iPhone 17 | Kontakt.ge", "… - 809 ლარი | მეგატექნიკა"."""
    label = shop["host"].split(".")[0]
    while True:
        m = re.search(r"\s*[|–-]\s*([^|–-]{1,40})$", name)
        tail = m.group(1).strip().casefold() if m else ""
        if not m or not (label in tail or shop["name"].casefold() in tail
                         or re.fullmatch(r"[0-9 .,]+\s*(ლარი|₾|gel)", tail)):
            return name
        name = name[:m.start()].rstrip()


def read_product(merchant: str, url: str, page: str, rates: FxRates | None = None) -> dict[str, Any]:
    """What the shop publishes about one product, in the test shops' product shape. A price in
    another currency becomes lari at the official rate (`rates`), and the shop's own price stays
    with it as `foreign`."""
    shop = SHOPS[merchant]
    products, crumbs = _ld_products(page)
    if not products:
        raise ShopPageError("the page has no machine-readable product data")
    p = _pick(products, url)
    offers = p.get("offers")
    offer = offers[0] if isinstance(offers, list) and offers else offers if isinstance(offers, dict) else {}
    amount = _offer_amount(offer)
    if (own := _SHOP_PRICE.get(merchant)) is not None and (says := own(page)) is not None and amount and says < amount:
        amount = says
    currency = str(offer.get("priceCurrency") or ("GEL" if shop["country"] == "GE" else "")).upper()
    if amount is None:
        raise ShopPageError("the shop shows no price for this product")
    foreign = None
    if currency == "GEL":
        price = _tetri(amount)
    elif not re.fullmatch(r"[A-Z]{3}", currency):
        raise ShopPageError("the page does not say which currency its price is in")
    elif rates is None:
        raise NeedRates(currency)
    elif currency not in rates.per_unit:
        raise ShopPageError(f"the price is in {currency}, which the National Bank of Georgia does not quote")
    else:
        rate = rates.per_unit[currency]
        price = _tetri(amount * rate)
        foreign = {"amount": f"{amount:.2f}", "currency": currency, "rate": f"{rate.normalize():f}",
                   "date": rates.date, "source": "nbg"}
    if price < shop["min_price"]:
        raise ShopPageError("the shop shows no price for this product")
    name = p.get("name") if isinstance(p.get("name"), str) else ""
    if not name.strip():
        og = re.search(r'<meta[^>]+property="og:title"[^>]+content="([^"]+)"', page)
        name = html.unescape(og.group(1)) if og else ""
    name = _clean_name(re.sub(r"\s+", " ", html.unescape(name)).strip(), shop)[:120]
    if not name:
        raise ShopPageError("the page has no product name")
    brand = p.get("brand")
    brand = brand.get("name") if isinstance(brand, dict) else brand if isinstance(brand, str) else ""
    category_text = p.get("category") if isinstance(p.get("category"), str) else ""
    return {
        "sku": sku_for(url),
        "title": name,
        # the shop's own description is left out: marketing text with links would only add noise
        "description": (brand or "")[:100],
        "category": classify(category_text, " ".join(crumbs), urlsplit(url).path.replace("-", " "), name,
                             kind=shop["kind"]),
        "unit_price": price,
        "currency": "GEL",
        "stock": 10 if in_stock(merchant, page, offer) else 0,
        "link": url,
    } | ({"foreign": foreign} if foreign else {})


def normalise(merchant: str, url: str) -> str:
    """https, the shop's own host, no query or fragment. Anything else is refused."""
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower().removeprefix("www.")
    if parts.scheme not in ("https", "http") or host != SHOPS[merchant]["host"]:
        raise ShopPageError(f"not a {SHOPS[merchant]['host']} link")
    path = parts.path or "/"
    if any(seg in path.lower() for seg in ("/cart", "/checkout", "/search", "/account", "/profile")):
        raise ShopPageError("only product pages are read")
    keep = SHOPS[merchant].get("query", ())
    query = "&".join(f"{k}={v}" for k, v in parse_qsl(parts.query) if k in keep and re.fullmatch(r"[A-Za-z0-9_-]{1,40}", v))
    return urlunsplit(("https", parts.netloc.lower(), path, query, ""))


def sku_for(url: str) -> str:
    return "r-" + hashlib.sha256(url.encode()).hexdigest()[:16]


# ---------------------------------------------------------------- one shop


class CartItem(BaseModel):
    sku: Annotated[str, Field(min_length=1, max_length=64)]
    quantity: Annotated[int, Field(ge=1, le=100)] = 1
    options: dict[str, str] = Field(default_factory=dict, max_length=5)


# ---------------------------------------------------------------- robots.txt (RFC 9309)


@dataclass(frozen=True)
class RobotRules:
    """The rules of one robots.txt group: (allow?, path pattern) and the crawl delay, if any."""

    rules: tuple[tuple[bool, str], ...] = ()
    delay: float | None = None
    everything_disallowed: bool = False

    def allows(self, path: str) -> bool:
        """The longest matching pattern decides; on a tie, allow wins (RFC 9309, 2.2.2)."""
        if self.everything_disallowed:
            return False
        best: tuple[int, bool] | None = None
        for allow, pattern in self.rules:
            if _robots_match(pattern, path) and (best is None or (len(pattern), allow) > best):
                best = (len(pattern), allow)
        return True if best is None else best[1]


def _robots_match(pattern: str, path: str) -> bool:
    regex = re.escape(pattern).replace(r"\*", ".*")
    if regex.endswith(r"\$"):
        regex = regex[:-2] + "$"
    return re.match(regex, path) is not None


def parse_robots(text: str, agent: str = ROBOTS_AGENT) -> RobotRules:
    """The group for `agent` if the file names it, else the `*` group. Wildcards (*) and end
    anchors ($) are understood, which Python's urllib.robotparser does not do."""
    groups: list[tuple[set[str], list[tuple[bool, str]], list[float]]] = []
    current: tuple[set[str], list[tuple[bool, str]], list[float]] | None = None
    in_agents = False
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        key, value = (x.strip() for x in line.split(":", 1))
        key = key.lower()
        if key == "user-agent":
            if not in_agents:
                current = (set(), [], [])
                groups.append(current)
                in_agents = True
            current[0].add(value.lower())
            continue
        in_agents = False
        if current is None:
            continue
        if key in ("allow", "disallow") and value:
            current[1].append((key == "allow", value))
        elif key == "crawl-delay":
            with contextlib.suppress(ValueError):
                current[2].append(float(value))
    mine = [g for g in groups if agent.lower() in g[0]] or [g for g in groups if "*" in g[0]]
    rules = tuple(r for g in mine for r in g[1])
    delays = [d for g in mine for d in g[2]]
    return RobotRules(rules, max(delays) if delays else None)


ROBOTS_TTL = 24 * 3600.0
FX_TTL = 3600.0


class Reader:
    """Fetches pages politely: only what robots.txt allows, one request at a time per shop, the
    shop's crawl delay, a cache. Follows redirects itself, so every hop is checked the same way."""

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.transport = transport
        self.locks = {m: asyncio.Lock() for m in SHOPS}
        self.last: dict[str, float] = {}
        self.cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self.robots: dict[str, tuple[float, RobotRules]] = {}  # "https://host" -> rules
        self.fx: tuple[float, FxRates] | None = None

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=15, follow_redirects=False, transport=self.transport,
                                 headers={"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"})

    async def _rules(self, c: httpx.AsyncClient, origin: str) -> RobotRules:
        hit = self.robots.get(origin)
        if hit and time.monotonic() - hit[0] < ROBOTS_TTL:
            return hit[1]
        host = urlsplit(origin).hostname
        try:
            r = await c.get(origin + "/robots.txt", follow_redirects=True)
        except httpx.HTTPError as exc:
            raise ShopPageError(f"{host}: robots.txt did not answer, so nothing is read") from exc
        if r.status_code == 200:
            rules = parse_robots(r.text[:500_000])
        elif r.status_code in (401, 403) or r.status_code >= 500:
            rules = RobotRules(everything_disallowed=True)  # unclear: read nothing (fail closed)
        else:
            rules = RobotRules()  # no robots.txt: nothing is disallowed (RFC 9309, 2.3.1.3)
        self.robots[origin] = (time.monotonic(), rules)
        return rules

    async def rates(self) -> FxRates:
        """Today's official rates from the National Bank of Georgia, kept for an hour."""
        if self.fx and time.monotonic() - self.fx[0] < FX_TTL:
            return self.fx[1]
        try:
            async with self._client() as c:
                r = await c.get(NBG_RATES)
            day = json.loads(r.text, parse_float=Decimal)[0]
            per_unit = {str(x["code"]).upper(): Decimal(x["rate"]) / Decimal(x["quantity"])
                        for x in day["currencies"] if Decimal(x["rate"]) > 0 and int(x["quantity"]) > 0}
            rates = FxRates(str(day["date"])[:10], per_unit)
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, InvalidOperation) as exc:
            raise ShopPageError("the National Bank of Georgia's rates could not be read, so a foreign price cannot be shown in lari") from exc
        self.fx = (time.monotonic(), rates)
        return rates

    async def product(self, merchant: str, url: str, max_age: float = PRICE_TTL) -> dict[str, Any]:
        hit = self.cache.get(url)
        if hit and time.monotonic() - hit[0] < max_age:
            return copy.deepcopy(hit[1])
        shop = SHOPS[merchant]
        async with self.locks[merchant], self._client() as c:
            target = url
            for _ in range(5):
                parts = urlsplit(target)
                if (parts.hostname or "").lower().removeprefix("www.") != shop["host"] or parts.scheme != "https":
                    raise ShopPageError("the link led to another site")
                origin = f"https://{parts.netloc.lower()}"
                fresh = origin in self.robots and time.monotonic() - self.robots[origin][0] < ROBOTS_TTL
                rules = await self._rules(c, origin)
                if not fresh:  # reading robots.txt was a request too: the delay counts from it
                    self.last[merchant] = time.monotonic()
                path = parts.path or "/"
                if not rules.allows(path + (f"?{parts.query}" if parts.query else "")):
                    raise ShopPageError(f"{shop['host']}'s robots.txt does not allow reading this page")
                wait = max(shop.get("delay", 0.5), rules.delay or 0) - (time.monotonic() - self.last.get(merchant, 0))
                if wait > 0:
                    await asyncio.sleep(min(wait, 30))
                try:
                    resp = await c.get(target)
                except httpx.HTTPError as exc:
                    raise ShopPageError(f"{shop['host']} did not answer ({type(exc).__name__})") from exc
                finally:
                    self.last[merchant] = time.monotonic()
                if resp.is_redirect and resp.headers.get("location"):
                    target = str(resp.url.join(resp.headers["location"]))
                    continue
                break
            else:
                raise ShopPageError(f"{shop['host']} redirected too many times")
        if resp.status_code != 200:
            raise ShopPageError(f"{shop['host']} answered {resp.status_code}")
        body = resp.content[:MAX_PAGE]
        if body[:2] == b"\x1f\x8b":
            body = gzip.decompress(body)
        page = body.decode("utf-8", "ignore")
        try:
            product = read_product(merchant, url, page)
        except NeedRates:
            product = read_product(merchant, url, page, await self.rates())
        self.cache[url] = (time.monotonic(), product)
        return copy.deepcopy(product)


class Shop:
    def __init__(self, merchant: str, reader: Reader, registry: dict[str, str], save: Any) -> None:
        self.merchant = merchant
        self.reader = reader
        self.registry = registry  # sku -> url, for every product looked up (all shops share it)
        self.save = save
        # checkout_id -> {"items": [...], "delivery": the address control gave, or None}
        self.checkouts: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    async def lookup(self, url: str) -> dict[str, Any]:
        clean = normalise(self.merchant, url)
        product = await self.reader.product(self.merchant, clean)
        if self.registry.get(product["sku"]) != clean:
            self.registry[product["sku"]] = clean
            self.save()
        return product

    async def product(self, sku: str, max_age: float = PRICE_TTL) -> dict[str, Any]:
        url = self.registry.get(sku)
        if url is None or urlsplit(url).hostname.removeprefix("www.") != SHOPS[self.merchant]["host"]:
            raise ShopPageError(f"product {sku} not found: look it up by its link first")
        return await self.reader.product(self.merchant, url, max_age)

    async def render(self, checkout_id: str, max_age: float) -> dict[str, Any]:
        lines = []
        cart = self.checkouts[checkout_id]
        for item in cart["items"]:
            p = await self.product(item["sku"], max_age)
            if p["stock"] <= 0:  # sold out since the cart was made: the bank must not pay for it
                raise ShopPageError(f"{p['title']}: out of stock at the shop")
            lines.append({"sku": p["sku"], "title": p["title"], "category": p["category"],
                          "quantity": item["quantity"], "unit_price": p["unit_price"], "options": {}})
        out = {"checkout_id": checkout_id, "merchant": self.merchant, "currency": "GEL", "lines": lines,
               "total": sum(line["quantity"] * line["unit_price"] for line in lines)}
        if cart.get("delivery"):
            out["delivery"] = copy.deepcopy(cart["delivery"])
        return out

    async def create_checkout(self, items: list[CartItem], delivery: dict[str, str] | None = None) -> dict[str, Any]:
        if not items:
            raise ShopPageError("cart is empty")
        merged: dict[str, int] = {}
        for it in items:
            if it.options:
                raise ShopPageError(f"{it.sku}: choose the variant on the shop's page and look up its own link")
            p = await self.product(it.sku)
            if p["stock"] <= 0:
                raise ShopPageError(f"{p['title']}: out of stock at the shop")
            merged[it.sku] = merged.get(it.sku, 0) + it.quantity
        with self._lock:
            checkout_id = "rco-" + secrets.token_hex(6)
            self.checkouts[checkout_id] = {"items": [{"sku": s, "quantity": q} for s, q in merged.items()],
                                           "delivery": dict(delivery) if delivery else None}
        return await self.render(checkout_id, PRICE_TTL)

    async def get_checkout(self, checkout_id: str) -> dict[str, Any]:
        if checkout_id not in self.checkouts:
            raise ShopPageError(f"checkout {checkout_id} not found")
        # control asks this right before paying: read the shop's price and stock again, so a change shows
        return await self.render(checkout_id, max_age=10.0)


def build_mcp(shop: Shop) -> MCPServer:
    server = MCPServer(f"{shop.merchant}-real", instructions=f"{SHOPS[shop.merchant]['host']}: read-only, orders simulated")

    async def guarded(key: str, work: Any) -> dict[str, Any]:
        try:
            return {key: await work}
        except ShopPageError as exc:  # the reason travels back to control, and on to the assistant
            return {"error": str(exc)}

    @server.tool()
    async def lookup(url: str) -> dict[str, Any]:
        """Read one product page of this shop: name, price, availability, as the shop publishes them."""
        return await guarded("product", shop.lookup(url))

    @server.tool()
    async def search_products(query: str = "", category: str | None = None, limit: int = 10) -> dict[str, Any]:
        """Real shops are not searched here: the assistant searches the web and looks products up by link."""
        return {"products": []}

    @server.tool()
    async def get_product(sku: str) -> dict[str, Any]:
        """One product looked up before, with its current price."""
        return await guarded("product", shop.product(sku))

    @server.tool()
    async def create_checkout(items: list[CartItem], delivery: dict[str, str] | None = None) -> dict[str, Any]:
        """A simulated cart at this shop, at the shop's current prices, to be sent to `delivery`.
        Nothing is ordered at the shop."""
        return await guarded("checkout", shop.create_checkout(items, delivery))

    @server.tool()
    async def get_checkout(checkout_id: str) -> dict[str, Any]:
        """The cart with prices read from the shop again."""
        return await guarded("checkout", shop.get_checkout(checkout_id))

    return server


def build_app(data_dir: Path | None = None, transport: httpx.AsyncBaseTransport | None = None,
              allowed_hosts: list[str] | None = None) -> tuple[Starlette, dict[str, Shop]]:
    data_dir = data_dir or Path(os.environ.get("REALSHOPS_DATA", "/data"))
    registry_file = data_dir / "registry.json"
    try:
        registry: dict[str, str] = json.loads(registry_file.read_text())
    except (OSError, ValueError):
        registry = {}

    def save() -> None:
        with contextlib.suppress(OSError):
            registry_file.write_text(json.dumps(registry))

    reader = Reader(transport)
    shops = {m: Shop(m, reader, registry, save) for m in SHOPS}
    hosts = allowed_hosts or [h.strip() for h in os.environ.get(
        "REALSHOPS_ALLOWED_HOSTS", "realshops:8005,localhost:*,127.0.0.1:*").split(",") if h.strip()]
    security = TransportSecuritySettings(allowed_hosts=hosts, allowed_origins=[])
    apps = {m: build_mcp(s).streamable_http_app(stateless_http=True, json_response=True, transport_security=security)
            for m, s in shops.items()}

    async def health(_: Request) -> JSONResponse:
        return JSONResponse({"status": "ok", "shops": {m: s["host"] for m, s in SHOPS.items()}})

    async def shop_list(_: Request) -> JSONResponse:
        """The real shops, for control (and through it the bank app and the assistant)."""
        return JSONResponse({"shops": [{"merchant": m, "host": s["host"], "name": s["name"], "kind": s["kind"],
                                        "country": s["country"]} for m, s in SHOPS.items()]})

    @contextlib.asynccontextmanager
    async def lifespan(_app: Starlette):
        async with contextlib.AsyncExitStack() as stack:
            for a in apps.values():
                await stack.enter_async_context(a.router.lifespan_context(a))
            yield

    routes = [Route("/health", health), Route("/shops", shop_list), *[Mount(f"/{m}", app=a) for m, a in apps.items()]]
    return Starlette(routes=routes, lifespan=lifespan), shops


app, SHOPS_BY_ID = build_app() if os.environ.get("REALSHOPS_SKIP_AUTOAPP") != "1" else (None, {})
