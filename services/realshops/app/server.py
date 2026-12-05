"""Real Georgian shops, read-only, as MCP servers with the same tools as the test shops.

The assistant (the user's Claude) finds products on the open web itself. When it wants one, it
gives Mandaturi the product's link; control asks this service to open that page and read what
the shop itself publishes for machines (schema.org Product data: name, price, availability;
for alta.ge also its own page state, whose JSON-LD can say InStock on a sold-out product).
That reading, not the assistant's word, is what the buyer sees and signs.

Only product pages of the shops below are opened: each one's robots rules allow automated access
to product pages (checked 2026-12-05). Search pages, carts and checkouts are never touched.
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
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlsplit, urlunsplit

import httpx
from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel, Field
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route

USER_AGENT = "MandaturiDemo/0.1 (hackathon demo; read-only product lookup)"

# merchant id -> (host, name, kind). `min_price` (tetri): a lower price is a shop's placeholder, not a price.
SHOPS: dict[str, dict[str, Any]] = {
    "zoommer": {"host": "zoommer.ge", "kind": "electronics", "min_price": 200},
    "alta": {"host": "alta.ge", "kind": "electronics", "min_price": 200},
    "ee": {"host": "ee.ge", "kind": "electronics", "min_price": 200, "delay": 5.0},  # robots: crawl-delay 5
    "extra": {"host": "extra.ge", "kind": "marketplace", "min_price": 1},
    "mymarket": {"host": "mymarket.ge", "kind": "marketplace", "min_price": 1},
    "europroduct": {"host": "europroduct.ge", "kind": "groceries", "min_price": 1},
}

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
    ("books", ("book", "წიგნ", "wign", "tsign")),
    ("toys", ("toy", "lego", "puzzle", "სათამაშ", "satamash")),
    ("kitchen", ("pan", "pot", "plate", "knife", "cookware", "ჭურჭელ", "ქვაბ", "ტაფა", "churchel")),
    ("furniture", ("furniture", "chair", "table", "sofa", "bed", "shelf", "ავეჯ", "სკამ", "მაგიდ", "aveji")),
    ("home", ("pillow", "blanket", "towel", "curtain", "carpet", "decor", "ბალიშ", "პირსახოც", "ფარდა")),
    ("tools", ("drill", "hammer", "screwdriver", "tool", "extension cord", "ხელსაწყო", "ბურღ", "დამაგრძელებ", "damagrdzelebel",
               "mshenebloba", "remont")),
    ("drinks", ("vodka", "wine", "beer", "juice", "water", "soda", "lemonade", "whisky", "cognac", "drink", "სასმელ",
                "ღვინ", "წვენ", "წყალ", "არაყ")),
    ("hygiene", ("soap", "shampoo", "toothpaste", "deodorant", "hygiene", "საპონ", "შამპუნ", "პასტა")),
    ("cleaning", ("detergent", "cleaning", "dish soap", "sponge", "სარეცხი ფხვნილ", "დასუფთავ")),
    ("groceries", ("cheese", "milk", "bread", "chocolate", "coffee", "tea", "sugar", "rice", "pasta", "meat", "egg",
                   "snack", "candy", "ყველ", "რძე", "პური", "შოკოლად", "ყავა", "ჩაი")),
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
    return {"groceries": "groceries", "electronics": "electronics"}.get(kind, "other")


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
                types = types if isinstance(types, list) else [types]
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


def _price_tetri(value: Any) -> int | None:
    if isinstance(value, bool) or value in (None, ""):
        return None
    try:
        lari = float(str(value).replace(",", ".").replace(" ", ""))
    except ValueError:
        return None
    return round(lari * 100) if lari > 0 else None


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


def read_product(merchant: str, url: str, page: str) -> dict[str, Any]:
    """What the shop publishes about one product, in the test shops' product shape."""
    shop = SHOPS[merchant]
    products, crumbs = _ld_products(page)
    if not products:
        raise ShopPageError("the page has no machine-readable product data")
    p = products[0]
    offers = p.get("offers")
    offer = offers[0] if isinstance(offers, list) and offers else offers if isinstance(offers, dict) else {}
    price = _price_tetri(offer.get("price") if offer.get("price") is not None else offer.get("lowPrice"))
    currency = str(offer.get("priceCurrency") or "GEL").upper()
    if price is None or price < shop["min_price"]:
        raise ShopPageError("the shop shows no price for this product")
    if currency != "GEL":
        raise ShopPageError(f"price is in {currency}, not GEL")
    name = p.get("name") if isinstance(p.get("name"), str) else ""
    if not name.strip():
        og = re.search(r'<meta[^>]+property="og:title"[^>]+content="([^"]+)"', page)
        name = html.unescape(og.group(1)) if og else ""
    name = re.sub(r"\s+", " ", html.unescape(name)).strip()[:120]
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
    }


def normalise(merchant: str, url: str) -> str:
    """https, the shop's own host, no query or fragment. Anything else is refused."""
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower().removeprefix("www.")
    if parts.scheme not in ("https", "http") or host != SHOPS[merchant]["host"]:
        raise ShopPageError(f"not a {SHOPS[merchant]['host']} link")
    path = parts.path or "/"
    if any(seg in path.lower() for seg in ("/cart", "/checkout", "/search", "/account", "/profile")):
        raise ShopPageError("only product pages are read")
    return urlunsplit(("https", parts.netloc.lower(), path, "", ""))


def sku_for(url: str) -> str:
    return "r-" + hashlib.sha256(url.encode()).hexdigest()[:16]


# ---------------------------------------------------------------- one shop


class CartItem(BaseModel):
    sku: Annotated[str, Field(min_length=1, max_length=64)]
    quantity: Annotated[int, Field(ge=1, le=100)] = 1
    options: dict[str, str] = Field(default_factory=dict, max_length=5)


class Reader:
    """Fetches pages politely: one request at a time per shop, the shop's crawl delay, a cache."""

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.transport = transport
        self.locks = {m: asyncio.Lock() for m in SHOPS}
        self.last: dict[str, float] = {}
        self.cache: dict[str, tuple[float, dict[str, Any]]] = {}

    async def product(self, merchant: str, url: str, max_age: float = PRICE_TTL) -> dict[str, Any]:
        hit = self.cache.get(url)
        if hit and time.monotonic() - hit[0] < max_age:
            return copy.deepcopy(hit[1])
        async with self.locks[merchant]:
            wait = SHOPS[merchant].get("delay", 0.5) - (time.monotonic() - self.last.get(merchant, 0))
            if wait > 0:
                await asyncio.sleep(wait)
            try:
                async with httpx.AsyncClient(timeout=15, follow_redirects=True, transport=self.transport,
                                             headers={"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"}) as c:
                    resp = await c.get(url)
            except httpx.HTTPError as exc:
                raise ShopPageError(f"{SHOPS[merchant]['host']} did not answer ({type(exc).__name__})") from exc
            finally:
                self.last[merchant] = time.monotonic()
        if resp.status_code != 200:
            raise ShopPageError(f"{SHOPS[merchant]['host']} answered {resp.status_code}")
        if urlsplit(str(resp.url)).hostname not in (SHOPS[merchant]["host"], "www." + SHOPS[merchant]["host"]):
            raise ShopPageError("the link led to another site")
        body = resp.content[:MAX_PAGE]
        if body[:2] == b"\x1f\x8b":
            body = gzip.decompress(body)
        product = read_product(merchant, url, body.decode("utf-8", "ignore"))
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

    @contextlib.asynccontextmanager
    async def lifespan(_app: Starlette):
        async with contextlib.AsyncExitStack() as stack:
            for a in apps.values():
                await stack.enter_async_context(a.router.lifespan_context(a))
            yield

    routes = [Route("/health", health), *[Mount(f"/{m}", app=a) for m, a in apps.items()]]
    return Starlette(routes=routes, lifespan=lifespan), shops


app, SHOPS_BY_ID = build_app() if os.environ.get("REALSHOPS_SKIP_AUTOAPP") != "1" else (None, {})
