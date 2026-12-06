"""Two HTTP interfaces over one Control instance.

UI API (port 8000, published to the host): used by the browser. Every state change that
matters is signed by the user's key (mandates, approvals, revocations, new keys).
Agent API (port 8100, agent network only): the agent's ONLY tools.

Network guard (DECISIONS D23): if AGENT_IP is set, the UI API refuses connections from
the agent's address and the agent API accepts only that address. So even if the agent
is compromised it cannot reach "register a key" or "approve" endpoints.
CSRF guard: state-changing UI requests must be JSON and, if the browser sends an
Origin header, it must be one of WEB_ORIGINS.
"""

from __future__ import annotations

import hmac
from typing import Annotated, Any, Literal

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .service import Control, ControlError

Token = Annotated[str, StringConstraints(min_length=10, max_length=8000)]
Id = Annotated[str, StringConstraints(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$")]


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class KeyIn(_In):
    jwk: dict[str, Any]
    endorsement: Token | None = None


class TokenIn(_In):
    token: Token


class MandateIn(_In):
    token: Token
    request_id: Id | None = None  # the permission request this mandate answers, if any


class RequestItemIn(_In):
    """A test shop's product by merchant and sku, or a real shop's product by its page link."""

    merchant: Id | None = None
    sku: Id | None = None
    url: Annotated[str, StringConstraints(min_length=10, max_length=500)] | None = None
    quantity: Annotated[int, Field(strict=True, ge=1, le=20)] = 1
    options: dict[str, str] = Field(default_factory=dict, max_length=5)


class PermissionRequestIn(_In):
    """An assistant asks the buyer for a permission. Prices and titles are looked up by control,
    never taken from the assistant."""

    agent_kid: Annotated[str, StringConstraints(min_length=43, max_length=43)] | None = None
    kind: Literal["exact", "broad"]
    task: Annotated[str, StringConstraints(min_length=1, max_length=500)]
    items: Annotated[list[RequestItemIn], Field(max_length=10)] = Field(default_factory=list)
    wait_for_price: Annotated[int, Field(strict=True, ge=1)] | None = None  # exact, one item: buy at or below
    days: Annotated[int, Field(strict=True, ge=1, le=30)] = 1
    budget: Annotated[int, Field(strict=True, ge=1, le=10_000_000)] | None = None  # broad, tetri
    auto_limit: Annotated[int, Field(strict=True, ge=0, le=10_000_000)] | None = None
    categories: Annotated[list[Id], Field(max_length=20)] = Field(default_factory=list)
    merchants: Annotated[list[Id], Field(max_length=10)] = Field(default_factory=list)


class LookupIn(_In):
    url: Annotated[str, StringConstraints(min_length=10, max_length=500)]
    agent_kid: Annotated[str, StringConstraints(max_length=100)] | None = None


class ActivityIn(_In):
    """What the assistant reports doing where control cannot see (its own web searches, notes), and
    "start" when a new search begins."""

    agent_kid: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    kind: Literal["web_search", "note", "start"]
    query: Annotated[str, StringConstraints(max_length=200)] = ""
    shops: Annotated[list[Annotated[str, StringConstraints(max_length=60)]], Field(max_length=8)] = []
    note: Annotated[str, StringConstraints(max_length=500)] = ""
    text: Annotated[str, StringConstraints(max_length=1000)] = ""


class SwitchIn(_In):
    on: bool


class CallbackIn(BaseModel):
    """What TBC posts to the callback URL: the payment id and nothing else."""

    model_config = ConfigDict(extra="ignore")
    PaymentId: Annotated[str, StringConstraints(min_length=1, max_length=64)]


class AddressIn(_In):
    """One delivery address in the buyer's book. Checked in full against models.Delivery."""

    label: Annotated[str, StringConstraints(max_length=40)]
    recipient: Annotated[str, StringConstraints(max_length=100)]
    phone: Annotated[str, StringConstraints(max_length=30)]
    country: Annotated[str, StringConstraints(max_length=2)]
    region: Annotated[str, StringConstraints(max_length=60)] = ""
    city: Annotated[str, StringConstraints(max_length=60)]
    line1: Annotated[str, StringConstraints(max_length=120)]
    line2: Annotated[str, StringConstraints(max_length=120)] = ""
    postal_code: Annotated[str, StringConstraints(max_length=20)] = ""
    note: Annotated[str, StringConstraints(max_length=200)] = ""
    default: bool = False


class WalletIn(_In):
    provider: str
    mock_token: str | None = None


class PriceIn(_In):
    merchant: Id
    sku: Id
    unit_price: Annotated[int, Field(strict=True, ge=0, le=10_000_000)]


class AgentRegisterIn(_In):
    name: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    jwk: dict[str, Any]


class SuggestIn(_In):
    task: Annotated[str, StringConstraints(min_length=1, max_length=500)]


class OptionsIn(_In):
    task: Annotated[str, StringConstraints(min_length=1, max_length=500)]
    answers: dict[str, str] = Field(default_factory=dict, max_length=10)
    max_price: Annotated[int, Field(strict=True, ge=1, le=100_000_000)] | None = None


class SearchIn(_In):
    mandate_id: Id | None = None  # none: looking before any permission exists (the firewall still applies)
    query: Annotated[str, StringConstraints(max_length=100)] = ""
    category: Id | None = None
    merchant: Id | None = None
    limit: Annotated[int, Field(ge=1, le=20)] = 10
    agent_kid: Annotated[str, StringConstraints(max_length=100)] | None = None  # keeps it in the buyer's live trail


class ProductIn(_In):
    mandate_id: Id | None = None
    merchant: Id
    sku: Id
    agent_kid: Annotated[str, StringConstraints(max_length=100)] | None = None


class CheckoutItem(_In):
    sku: Id
    quantity: Annotated[int, Field(strict=True, ge=1, le=100)] = 1
    options: dict[str, str] = Field(default_factory=dict, max_length=5)


class CheckoutIn(_In):
    mandate_id: Id
    merchant: Id
    items: Annotated[list[CheckoutItem], Field(min_length=1, max_length=20)]


class PayIn(_In):
    closed_mandate: Token


class MessageIn(_In):
    mandate_id: Id
    text: Annotated[str, StringConstraints(min_length=1, max_length=2000)]
    final: bool = False


def _error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ControlError)
    async def _control_error(_: Request, exc: ControlError) -> JSONResponse:
        return JSONResponse({"error": exc.code, "message": exc.message}, status_code=exc.status)


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else ""


# ====================================================================== UI API


def build_ui_app(control: Control) -> FastAPI:
    s = control.settings
    app = FastAPI(title="მანდატური — control (UI API)", version="0.2.0")
    _error_handlers(app)

    @app.middleware("http")
    async def guards(request: Request, call_next):
        if s.agent_ips and _client_ip(request) in s.agent_ips:
            return JSONResponse({"error": "forbidden_for_agent"}, status_code=403)
        if request.method not in ("GET", "HEAD", "OPTIONS") and request.url.path != "/wallet/flitt/return":
            ctype = request.headers.get("content-type", "")
            if not ctype.startswith("application/json"):
                return JSONResponse({"error": "json_required"}, status_code=415)
            origin = request.headers.get("origin")
            if origin and origin not in s.web_origins:
                return JSONResponse({"error": "origin_not_allowed"}, status_code=403)
        return await call_next(request)

    app.add_middleware(
        CORSMiddleware, allow_origins=s.web_origins, allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["Content-Type", "Last-Event-ID"], allow_credentials=False,
    )

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok"}

    @app.get("/config")
    def config() -> dict:
        return {"merchants": control.shops.merchants, "demo_mode": s.demo_mode,
                "flitt_enabled": s.flitt_enabled,
                "test_merchants": list(getattr(control.shops, "test_merchants", control.shops.merchants)),
                "real_shops": control.real_shops(),
                "test_catalogs": control.test_catalogs_on()}

    # ---- keys and agents
    @app.post("/users/{user_id}/keys")
    async def add_key(user_id: Id, body: KeyIn) -> dict:
        return await control.register_user_key(user_id, body.jwk, body.endorsement)

    @app.get("/users/keys")
    def keys() -> list[dict]:
        return control.store.user_keys()

    @app.get("/agents")
    def agents() -> list[dict]:
        return control.store.agents()

    @app.get("/activity")
    def activity() -> list[dict]:
        """What each assistant is looking at now, before it asks for anything."""
        return control.activity()

    # ---- mandates
    @app.post("/mandates/suggest")
    async def suggest(body: SuggestIn) -> dict:
        """Categories and shops for the form, from the request. A proposal; the user signs the mandate."""
        return await control.suggest_scope(body.task)

    @app.post("/shopping/options")
    async def shopping_options(body: OptionsIn) -> dict:
        return await control.shopping_options(body.task, body.answers, body.max_price)

    @app.post("/mandates")
    async def create_mandate(body: MandateIn) -> dict:
        return await control.register_mandate(body.token, body.request_id)

    @app.get("/permission-requests")
    def permission_requests() -> list[dict]:
        return control.permission_requests()

    @app.post("/permission-requests")
    async def ui_permission_request(body: PermissionRequestIn) -> dict:
        # the demo's simulated assistant, which runs in the page; it asks as the built-in agent
        return await control.create_permission_request(body.model_dump(), builtin=True)

    @app.post("/permission-requests/{request_id}/deny")
    def deny_permission_request(request_id: str) -> dict:
        return control.deny_permission_request(request_id)

    @app.get("/mandates")
    def list_mandates() -> list[dict]:
        return [control.mandate_view(m.mandate_id) for m in control.store.mandates()]

    @app.get("/mandates/{mandate_id}")
    def get_mandate(mandate_id: Id) -> dict:
        return control.mandate_view(mandate_id)

    @app.post("/mandates/{mandate_id}/run")
    async def run_again(mandate_id: str) -> dict:
        return await control.run_again(mandate_id)

    @app.post("/mandates/{mandate_id}/revoke")
    async def revoke(mandate_id: Id, body: TokenIn) -> dict:
        return await control.revoke_mandate(mandate_id, body.token)

    # ---- approvals and payments
    @app.get("/approvals")
    def approvals(status: str | None = None) -> list[dict]:
        control.expire_approvals()
        return control.store.approvals(status)

    @app.post("/approvals/{approval_id}/resolve")
    async def resolve(approval_id: Id, body: TokenIn) -> dict:
        return await control.resolve_approval(approval_id, body.token)

    @app.get("/payments")
    def payments(mandate_id: str | None = None) -> list[dict]:
        return control.store.payments(mandate_id)

    @app.post("/payments/callback")
    async def payment_callback(body: CallbackIn) -> dict:
        # From the bank. Always 200: the bank learns nothing from the answer, and nothing is
        # believed from the call; control asks the bank itself.
        await control.payment_callback(body.PaymentId)
        return {"ok": True}

    @app.post("/payments/{order_id}/refund")
    async def refund(order_id: str, body: TokenIn) -> dict:
        return await control.request_refund(order_id, body.token)

    @app.get("/quarantine")
    def quarantine() -> list[dict]:
        return control.store.quarantine()

    # ---- audit
    @app.get("/audit")
    def audit(limit: int = 200) -> list[dict]:
        entries = list(control.audit.entries())
        return [e.__dict__ for e in entries[-max(1, min(limit, 2000)):]]

    @app.get("/audit/entry/{seq}")
    def audit_entry(seq: int) -> dict:
        """Lets a client that remembers (seq, hash) check the chain was not rewritten."""
        row = control.db.conn.execute("SELECT seq, hash FROM audit_log WHERE seq = ?", (seq,)).fetchone()
        if row is None:
            raise ControlError(404, "no_such_entry")
        return {"seq": row["seq"], "hash": row["hash"]}

    @app.get("/audit/verify")
    def audit_verify() -> dict:
        check = control.audit.verify_chain()
        return {"ok": check.ok, "entries_checked": check.entries_checked, "first_bad_seq": check.first_bad_seq,
                "problem": check.problem, "head": control.audit.head()}

    # ---- live updates
    @app.get("/events")
    async def events(request: Request) -> StreamingResponse:
        try:
            last = int(request.headers.get("last-event-id") or request.query_params.get("last_id") or 0)
        except ValueError:
            last = 0
        return StreamingResponse(control.events.stream(last), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    # ---- delivery addresses
    @app.get("/addresses")
    def addresses() -> list[dict]:
        return control.addresses()

    @app.post("/addresses")
    def add_address(body: AddressIn) -> dict:
        return control.save_address(None, body.model_dump(exclude={"default"}), body.default)

    @app.put("/addresses/{address_id}")
    def edit_address(address_id: Id, body: AddressIn) -> dict:
        return control.save_address(address_id, body.model_dump(exclude={"default"}), body.default)

    @app.delete("/addresses/{address_id}")
    def delete_address(address_id: Id) -> dict:
        return control.delete_address(address_id)

    # ---- wallet (payment method on file)
    @app.get("/wallet")
    def wallet() -> dict:
        return control.wallet()

    @app.put("/wallet")
    def set_wallet(body: WalletIn) -> dict:
        return control.set_wallet(body.provider, body.mock_token)

    @app.post("/wallet/flitt/enrol")
    async def flitt_enrol() -> dict:
        return {"checkout_url": await control.flitt_start_enrolment()}

    @app.post("/wallet/flitt/return")
    async def flitt_return(request: Request) -> RedirectResponse:
        form = await request.form()
        ok = await control.flitt_finish_enrolment({k: str(v) for k, v in form.items()})
        return RedirectResponse(f"{s.web_url}/?flitt={'ok' if ok else 'failed'}", status_code=303)

    # ---- demo controls (DEMO_MODE only)
    @app.post("/demo/price")
    async def demo_price(body: PriceIn) -> dict:
        if not s.demo_mode:
            raise ControlError(404, "not_found")
        await control.shops.admin_set_price(body.merchant, body.sku, body.unit_price)
        with control.db.transaction():
            control.audit.append("user", "demo_price_changed", ref=f"{body.merchant}/{body.sku}={body.unit_price}")
        control.events.publish("demo", text=f"{body.merchant}/{body.sku}: ფასი შეიცვალა", **body.model_dump())
        return {"ok": True}

    @app.put("/demo/test-catalogs")
    def demo_test_catalogs(body: SwitchIn) -> dict:
        if not s.demo_mode:
            raise ControlError(404, "not_found")
        return control.set_test_catalogs(body.on)

    @app.post("/demo/reset-keys")
    def demo_reset_keys() -> dict:
        if not s.demo_mode:
            raise ControlError(404, "not_found")
        with control.db.transaction():
            control.store.clear_user_keys()
            control.audit.append("user", "demo_user_keys_cleared")
        control.events.publish("demo", text="მომხმარებლის გასაღებები წაიშალა")
        return {"ok": True}

    return app


# ====================================================================== agent API


def build_agent_app(control: Control) -> FastAPI:
    s = control.settings
    app = FastAPI(title="მანდატური — control (agent API)", version="0.2.0")
    _error_handlers(app)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.url.path == "/health":
            return await call_next(request)
        if s.agent_ips and _client_ip(request) not in s.agent_ips:
            return JSONResponse({"error": "forbidden"}, status_code=403)
        auth = request.headers.get("authorization", "")
        expected = f"Bearer {s.agent_link_token}"
        if not hmac.compare_digest(auth.encode(), expected.encode()):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        return await call_next(request)

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok"}

    @app.post("/agent/v1/register")
    async def register(body: AgentRegisterIn) -> dict:
        return await control.register_agent(body.name, body.jwk)

    @app.get("/agent/v1/mandates/{mandate_id}")
    def mandate(mandate_id: Id) -> dict:
        view = control.mandate_view(mandate_id)
        return {k: view[k] for k in ("mandate_id", "status", "spent")} | {"claims": control.agent_claims(view["claims"])}

    @app.get("/agent/v1/shops")
    def shops() -> dict:
        """The real shops Mandaturi can read for the assistant: host, name, kind, country."""
        return {"shops": [{"merchant": m} | s for m, s in control.real_shops().items()]}

    @app.post("/agent/v1/search")
    async def search(body: SearchIn) -> dict:
        products = await control.search(body.mandate_id, body.query, body.category, body.merchant, body.limit,
                                         body.agent_kid)
        return {"products": products}

    @app.post("/agent/v1/permission-requests")
    async def agent_permission_request(body: PermissionRequestIn) -> dict:
        return await control.create_permission_request(body.model_dump(), builtin=False)

    @app.get("/agent/v1/permission-requests/{request_id}")
    def agent_permission_status(request_id: str) -> dict:
        return control.permission_request_view(request_id)

    @app.post("/agent/v1/lookup")
    async def agent_lookup(body: LookupIn) -> dict:
        return {"product": await control.lookup_url(body.url, body.agent_kid)}

    @app.post("/agent/v1/activity")
    def agent_activity(body: ActivityIn) -> dict:
        data = body.model_dump(exclude={"agent_kid", "kind"})
        return {"entry": control.report_activity(body.agent_kid, body.kind, data)}

    @app.post("/agent/v1/product")
    async def product(body: ProductIn) -> dict:
        return {"product": await control.get_product(body.mandate_id, body.merchant, body.sku, body.agent_kid)}

    @app.post("/agent/v1/checkouts")
    async def checkout(body: CheckoutIn) -> dict:
        items = [i.model_dump() for i in body.items]
        co = await control.create_checkout(body.mandate_id, body.merchant, items)
        out: dict[str, Any] = {"checkout": co}
        if "delivery" in co:
            d = control.agent_claims(control.mandate_view(body.mandate_id)["claims"])["delivery"]
            out["delivery_to"] = f"{d['label']}: {d['city']}, {d['country']}"
        return out

    @app.post("/agent/v1/payments")
    async def pay(body: PayIn) -> dict:
        return await control.pay(body.closed_mandate)

    @app.get("/agent/v1/payments/{cart_hash}")
    def payment_status(cart_hash: Annotated[str, StringConstraints(pattern=r"^sha256:[0-9a-f]{64}$")]) -> dict:
        control.expire_approvals()
        return control.outcome(cart_hash)

    @app.post("/agent/v1/messages")
    async def message(body: MessageIn) -> dict:
        await control.agent_message(body.mandate_id, body.text, body.final)
        return {"ok": True}

    return app
