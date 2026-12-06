"""Control's orchestration: everything that happens between the agent, the user, the
shops and the payment provider. The policy decision itself is the pure decide();
this module only gathers its inputs, stores its output and acts on it.

Invariants (each has tests in tests/test_service.py):
- The agent never talks to shops or payments; every call goes through here.
- Every shop response passes the firewall before the agent sees it.
- The checkout used for a decision is fetched by control itself, at decision time.
- `spent` is read and the decision is written in ONE write transaction, so two
  parallel payments cannot both fit into the same remaining budget.
- One cart_hash -> one decision -> at most one payment (primary/unique keys).
- An approval is the user's signature over the exact cart_hash. Approving re-runs the
  policy on a freshly fetched checkout: a human can turn an "ask" into a payment,
  never a "block".
- Nothing counts as paid until a separate status query confirms amount and currency.
"""

from __future__ import annotations

import asyncio
import json
import secrets
import time
from urllib.parse import urlsplit
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx
from pydantic import ValidationError

from . import firewall, reasons, taxonomy
from .audit import AuditLog
from .config import Settings
from .db import Database
from .events import EventBus
from .firewall import AgentProduct, CheckoutRejected, Quarantined
from .mandates import (
    APPROVAL_TYP,
    ENDORSE_TYP,
    REFUND_TYP,
    REVOKE_TYP,
    MandateError,
    jwk_thumbprint,
    unverified_claims,
    verify_open_mandate,
    verify_user_statement,
)
from .models import (
    ApprovalStatement,
    Checkout,
    Delivery,
    EcPublicJwk,
    KeyEndorsement,
    RefundStatement,
    RevokeStatement,
    checkout_for_agent,
)
from .money import format_gel
from .payments import ChargeRequest, PaymentAdapter, confirms
from .payments.flitt import FlittAdapter
from .payments.mock import MockGatewayAdapter
from .policy import evaluate
from .reasons import ReasonCode
from .shops import ShopError, ShopGateway
from .store import Store, items_of

APPROVAL_TTL_SECONDS = 10 * 60
AUTO_WINDOW_SECONDS = 10 * 60  # unasked payments at one shop within this time count together (D38)
MAX_MANDATE_SECONDS = 30 * 24 * 3600  # a mandate may run for at most 30 days
ACTIVITY_WINDOW_SECONDS = 3 * 3600  # what an assistant looked at counts towards its next request for this long
CLOCK_SKEW_SECONDS = 60
DISPATCH_RETRY_SECONDS = 10
STATEMENT_MAX_AGE = 5 * 60  # signed approvals/revocations must be fresh
MAX_ADDRESSES = 20
MOCK_TOKENS = ("tok_ok", "tok_declined", "tok_timeout", "tok_expired")


class ControlError(Exception):
    def __init__(self, status: int, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.status = status
        self.code = code
        self.message = message or code


def _title_of(sample: str) -> str | None:
    """The product's title from the firewall's stored copy, cleaned for display."""
    try:
        title = json.loads(sample).get("title")
    except (ValueError, AttributeError):
        return None
    if not isinstance(title, str):
        return None
    return firewall.strip_invisible(title)[:80] or None


def order_id_for(cart_hash: str) -> str:
    """Deterministic: the same cart can only ever map to the same gateway order."""
    return "mnd-" + cart_hash.removeprefix("sha256:")[:24]


@dataclass
class Control:
    settings: Settings
    db: Database
    audit: AuditLog
    store: Store
    shops: ShopGateway
    events: EventBus
    clock: Callable[[], int] = lambda: int(time.time())
    payment_transport: httpx.AsyncBaseTransport | None = None  # tests inject a fake gateway here
    agent_transport: httpx.AsyncBaseTransport | None = None

    # ================================================================ helpers

    def _audit(self, actor: str, action: str, **kw: Any) -> None:
        self.audit.append(actor, action, **kw)

    def _emit(self, type_: str, **data: Any) -> None:
        self.events.publish(type_, **data)
        self.events.publish("audit_head", head=self.audit.head())

    def _active_mandate(self, mandate_id: str):
        record = self.store.mandate(mandate_id)
        if record is None:
            raise ControlError(404, "unknown_mandate")
        if record.status != "active":
            raise ControlError(403, "mandate_revoked", reasons.mandate_revoked())
        if self.clock() >= record.claims["exp"]:
            raise ControlError(403, "mandate_expired", reasons.mandate_expired())
        return record

    def _quarantine(self, q: Quarantined, context: str, mandate_id: str | None = None) -> int:
        now = self.clock()
        known = self.store.quarantine_id(q.merchant, q.sku, q.sample)
        if known is not None:
            return known  # the same item again: already stored, audited and shown once
        with self.db.transaction():
            qid = self.store.add_quarantine(q.merchant, q.sku, list(q.rules), q.sample, now,
                                            evidence=list(q.evidence), mandate_id=mandate_id)
            self._audit(f"shop:{q.merchant}", "firewall_quarantine", decision="block",
                        reason_code=",".join(q.rules), ref=f"quarantine:{qid}", mandate_id=mandate_id,
                        reason_text=f"{context}: {q.sku or '-'}")
        self._emit("firewall_quarantine", id=qid, merchant=q.merchant, sku=q.sku, title=_title_of(q.sample),
                   rules=list(q.rules), evidence=list(q.evidence), context=context, mandate_id=mandate_id)
        return qid

    # ================================================================ keys

    async def register_user_key(self, user_id: str, jwk: dict[str, Any], endorsement: str | None) -> dict:
        try:
            key = EcPublicJwk.model_validate(jwk)
        except ValidationError as exc:
            raise ControlError(400, "invalid_jwk") from exc
        now = self.clock()
        new_kid = jwk_thumbprint(key)
        if self.store.has_user_key(user_id, new_kid):
            return {"user_id": user_id, "kid": new_kid}  # the browser says hello on every load
        if self.store.user_key_count(user_id) > 0 and new_kid not in self.store.trusted_user_keys():
            # Trust on first use only. Any further key must be endorsed by an existing key.
            if not endorsement:
                raise ControlError(403, "endorsement_required", "user already has a key")
            try:
                claims, owner = verify_user_statement(endorsement, self.store.trusted_user_keys(), ENDORSE_TYP)
                stmt = KeyEndorsement.model_validate(claims)
            except (MandateError, ValidationError) as exc:
                raise ControlError(403, "invalid_endorsement") from exc
            if owner.user_id != user_id or stmt.user_id != user_id or stmt.new_kid != new_kid:
                raise ControlError(403, "invalid_endorsement")
            if abs(now - stmt.iat) > STATEMENT_MAX_AGE:
                raise ControlError(403, "stale_statement")
        with self.db.transaction():
            kid = self.store.add_user_key(user_id, key, now)
            self._audit("user", "user_key_registered", mandate_id=None, ref=f"user:{user_id} kid:{kid}")
        self._emit("user_key_registered", user_id=user_id, kid=kid)
        return {"user_id": user_id, "kid": kid}

    async def register_agent(self, name: str, jwk: dict[str, Any]) -> dict:
        try:
            key = EcPublicJwk.model_validate(jwk)
        except ValidationError as exc:
            raise ControlError(400, "invalid_jwk") from exc
        now = self.clock()
        known = jwk_thumbprint(key) in self.store.agent_kids()
        # The agent registers when it starts. Whatever it was running before is gone with it.
        lost = [m for m in self.store.mandates_with_run(("running",)) if m.agent_kid == jwk_thumbprint(key)]
        with self.db.transaction():
            kid = self.store.upsert_agent(name[:64], key, now)
            if not known:
                self._audit("agent", "agent_key_registered", ref=f"agent:{name[:64]} kid:{kid}")
            for m in lost:
                self.store.set_run(m.mandate_id, "interrupted", now)
        self._emit("agent_registered", name=name[:64], kid=kid)
        for m in lost:
            self._emit("agent_run", mandate_id=m.mandate_id, status="interrupted",
                       mandate=self.mandate_view(m.mandate_id))
        return {"kid": kid}

    # ================================================================ mandates

    async def register_mandate(self, token: str, request_id: str | None = None) -> dict:
        now = self.clock()
        try:
            mandate = verify_open_mandate(token, self.store.trusted_user_keys())
        except MandateError as exc:
            with self.db.transaction():
                self._audit("user", "mandate_rejected", decision="block",
                            reason_code=ReasonCode.BAD_SIGNATURE, reason_text=reasons.bad_signature())
            raise ControlError(400, "bad_signature", reasons.bad_signature()) from exc
        agent_kid = jwk_thumbprint(mandate.cnf.jwk)
        if agent_kid not in self.store.agent_kids():
            raise ControlError(400, "unknown_agent_key", "cnf is not a registered agent key")
        if now >= mandate.exp:
            raise ControlError(400, "mandate_expired", reasons.mandate_expired())
        if mandate.nbf > now + CLOCK_SKEW_SECONDS:
            raise ControlError(400, "mandate_not_yet_valid",
                               "მანდატი მომავალში იწყება. შეამოწმე, სწორია თუ არა მოწყობილობის საათი.")
        if mandate.exp - now > MAX_MANDATE_SECONDS:
            raise ControlError(400, "mandate_too_long", "მანდატის ვადა 30 დღეს ვერ გადააჭარბებს.")
        unknown = [m for m in mandate.allowed_merchants if m not in self.shops.merchants]
        if unknown:
            raise ControlError(400, "unknown_merchant", f"ასეთი მაღაზია არ არის: {', '.join(unknown)}.")
        unknown = [c for c in mandate.allowed_categories if c not in taxonomy.CATEGORIES]
        if unknown:
            raise ControlError(400, "unknown_category", f"ასეთი კატეგორია არ არის: {', '.join(unknown)}.")
        request = self.store.permission_request(request_id) if request_id else None
        if request_id and (request is None or request["status"] != "pending"):
            raise ControlError(409, "request_not_pending", "ეს მოთხოვნა უკვე აღარ ელოდება პასუხს.")
        if request is not None and request["agent_kid"] != agent_kid:
            raise ControlError(400, "wrong_agent", "ნებართვა სხვა ასისტენტის გასაღებზეა გაცემული, ვიდრე ის, ვინც ითხოვა.")
        builtin = self.store.agent_name(agent_kid) == self.settings.builtin_agent_name
        try:
            with self.db.transaction():
                self.store.insert_mandate(mandate.mandate_id, mandate.user_id, agent_kid, token,
                                          mandate.model_dump(mode="json"), now)
                if request is not None:
                    self.store.resolve_permission_request(request["request_id"], "approved", now, mandate.mandate_id)
                if not builtin:
                    # an outside assistant (a user's own Claude over MCP) drives this mandate itself
                    self.store.set_run(mandate.mandate_id, "external", now)
                self._audit("user", "mandate_registered", mandate_id=mandate.mandate_id,
                            reason_text=mandate.task[:200],
                            ref=f"budget:{mandate.budget_total} auto_limit:{mandate.auto_limit_per_purchase}")
        except Exception as exc:
            if "UNIQUE" in str(exc):
                raise ControlError(409, "mandate_exists") from exc
            raise
        self._emit("mandate_registered", mandate=self.mandate_view(mandate.mandate_id))
        if request is not None:
            self._emit("permission_request", request=self.permission_request_view(request["request_id"]),
                       mandate_id=mandate.mandate_id)
        if builtin:
            asyncio.get_running_loop().create_task(self._dispatch_to_agent(mandate.mandate_id))
        return self.mandate_view(mandate.mandate_id)

    # ================================================================ shops: real ones, and the test catalogs

    def test_catalogs_on(self) -> bool:
        return bool(self.store.get_setting("test_catalogs", self.settings.test_catalogs_default))

    def searchable_merchants(self) -> list[str]:
        """Real shops are not searched here (the assistant searches the web and gives a link); the
        test shops, with their hostile products, only while the demo switch is on."""
        return list(getattr(self.shops, "test_merchants", self.shops.merchants)) if self.test_catalogs_on() else []

    def set_test_catalogs(self, on: bool) -> dict:
        with self.db.transaction():
            self.store.set_setting("test_catalogs", bool(on))
            self._audit("user", "test_catalogs_switched", ref=f"on:{bool(on)}")
        self._emit("demo", text="სატესტო კატალოგები " + ("ჩაირთო" if on else "გამოირთო"), test_catalogs=bool(on))
        return {"test_catalogs": bool(on)}

    def real_shops(self) -> dict[str, dict[str, Any]]:
        """The real shops Mandaturi can read, as services/realshops lists them."""
        return dict(getattr(self.shops, "real_shops", {}))

    def _merchant_at(self, host: str) -> str | None:
        return next((m for m, s in self.real_shops().items() if s["host"] == host), None)

    def real_merchant_for(self, url: str) -> str:
        host = (urlsplit(url.strip()).hostname or "").lower().removeprefix("www.")
        merchant = self._merchant_at(host)
        if merchant is not None:
            return merchant
        raise ControlError(400, "shop_not_supported",
                           f"{host or 'ამ მაღაზიას'} მანდატური ჯერ ვერ კითხულობს. რომელს კითხულობს, list_shops გეტყვის.")

    async def lookup_url(self, url: str, agent_kid: str | None = None) -> dict:
        """Read a real shop's product page, through the firewall. The assistant found the link on the
        web; what counts is what the shop's own page says, as read here.

        With the assistant's key, the page is also kept as its activity: the buyer watches what it
        looks at, and its next permission request carries the list (what it compared)."""
        self._known_agent(agent_kid)
        try:
            product = await self._read_url(url)
        except ControlError as exc:
            if agent_kid is not None:
                host = (urlsplit(url.strip()).hostname or "").lower().removeprefix("www.")
                merchant = self._merchant_at(host)
                self._record_activity(agent_kid, "lookup_failed", {
                    "merchant": merchant, "host": host[:100], "url": url[:500], "error": exc.code})
            raise
        if agent_kid is not None:
            self._record_activity(agent_kid, "lookup", {
                k: product.get(k) for k in ("merchant", "sku", "title", "category", "unit_price", "stock", "link", "foreign")})
        return product

    async def _read_url(self, url: str) -> dict:
        merchant = self.real_merchant_for(url)
        try:
            raw = await self.shops.lookup(merchant, url)
        except ShopError as exc:
            raise ControlError(422, "product_unreadable", str(exc)[:300]) from exc
        result = firewall.check_product(merchant, raw)
        if isinstance(result, Quarantined):
            self._quarantine(result, "lookup")
            raise ControlError(422, "product_quarantined", "ამ გვერდზე AI-სთვის განკუთვნილი ტექსტია: ფაირვოლმა დაბლოკა.")
        if not result.link or self.real_merchant_for(result.link) != merchant:
            raise ControlError(422, "product_unreadable", "the shop's page did not come back as itself")
        return result.model_dump()

    # ================================================================ activity: what the buyer watches

    def _known_agent(self, agent_kid: str | None) -> None:
        if agent_kid is not None and agent_kid not in self.store.agent_kids():
            raise ControlError(400, "unknown_agent_key", "ეს ასისტენტი ბანკთან დაკავშირებული არ არის.")

    def _record_seen(self, agent_kid: str, product: dict) -> None:
        """A product the assistant saw, as this shop gave it to control (checked, like a lookup)."""
        self._record_activity(agent_kid, "lookup", {
            k: product.get(k) for k in ("merchant", "sku", "title", "category", "unit_price", "stock", "link", "foreign")})

    def _record_blocked(self, agent_kid: str, merchant: str, title: str | None, quarantine_id: int) -> None:
        """A product the firewall kept from the assistant: the buyer can open what was hidden in it."""
        self._record_activity(agent_kid, "lookup_failed", {
            "merchant": merchant, "host": "", "url": "", "error": "product_quarantined",
            "title": (title or "")[:200], "quarantine_id": quarantine_id})

    def _record_activity(self, agent_kid: str, kind: str, data: dict[str, Any]) -> dict:
        now = self.clock()
        with self.db.transaction():
            entry_id = self.store.add_activity(agent_kid, kind, data, now)
        entry = {"id": entry_id, "agent_kid": agent_kid, "kind": kind, "at": now} | data
        self._emit("agent_activity", agent_kid=agent_kid, agent_name=self.store.agent_name(agent_kid), entry=entry)
        return entry

    def report_activity(self, agent_kid: str, kind: str, data: dict[str, Any]) -> dict:
        """What the assistant says it did where control cannot see: a web search, a note on why it
        skipped something. Shown to the buyer as the assistant's own words, never as checked."""
        if agent_kid not in self.store.agent_kids():
            raise ControlError(400, "unknown_agent_key", "ეს ასისტენტი ბანკთან დაკავშირებული არ არის.")
        if kind == "web_search":
            shops = [str(x)[:60] for x in (data.get("shops") or [])][:8]
            clean = {"query": str(data.get("query") or "")[:200], "shops": shops, "note": str(data.get("note") or "")[:500]}
            if not clean["query"]:
                raise ControlError(400, "invalid_activity", "რა მოძებნე?")
        elif kind == "note":
            clean = {"text": str(data.get("text") or "")[:1000]}
            if not clean["text"]:
                raise ControlError(400, "invalid_activity", "ცარიელი შეტყობინება.")
        elif kind == "start":  # a new search begins: what came before is not part of it
            with self.db.transaction():
                self.store.start_search(agent_kid, self.clock())
            self._emit("agent_activity", agent_kid=agent_kid, agent_name=self.store.agent_name(agent_kid), entry=None)
            return {"agent_kid": agent_kid, "kind": "start"}
        else:
            raise ControlError(400, "invalid_activity")
        return self._record_activity(agent_kid, kind, clean)

    def activity(self) -> list[dict]:
        """Each assistant's open activity (since its last permission request): what the buyer sees
        live while the assistant is still looking."""
        by_agent: dict[str, list[dict]] = {}
        for entry in self.store.open_activity(self.clock() - ACTIVITY_WINDOW_SECONDS):
            by_agent.setdefault(entry["agent_kid"], []).append(entry)
        return [{"agent_kid": kid, "agent_name": self.store.agent_name(kid), "entries": entries,
                 "updated_at": entries[-1]["at"]}
                for kid, entries in sorted(by_agent.items(), key=lambda kv: -kv[1][-1]["at"])]

    # ================================================================ permission requests

    async def create_permission_request(self, body: dict[str, Any], builtin: bool) -> dict:
        """An assistant asks for a permission; the buyer sees it in the bank app and signs or refuses.
        Nothing here grants anything. What the buyer sees (titles, prices, variants) is looked up
        by control in the shops, through the firewall, never taken from the assistant."""
        if builtin:
            agent_kid = self.store.agent_kid_by_name(self.settings.builtin_agent_name)
        else:
            agent_kid = body.get("agent_kid")
        if not agent_kid or agent_kid not in self.store.agent_kids():
            raise ControlError(400, "unknown_agent_key", "ეს ასისტენტი ბანკთან დაკავშირებული არ არის.")
        kind = body["kind"]
        out: dict[str, Any] = {"days": body.get("days") or 1}
        if kind == "exact":
            items = body.get("items") or []
            if not items:
                raise ControlError(400, "invalid_items", "ჩამოთვალე, რა უნდა იყიდოს.")
            checked = []
            for it in items:
                if it.get("url"):  # a real shop's product, found on the web by the assistant
                    found = await self._read_url(it["url"])
                    it = it | {"merchant": found["merchant"], "sku": found["sku"]}
                if not it.get("merchant") or not it.get("sku"):
                    raise ControlError(400, "invalid_items", "პროდუქტი მიუთითე ბმულით, ან მაღაზიით და კოდით.")
                if it["merchant"] not in self.shops.merchants:
                    raise ControlError(400, "unknown_merchant", f"ასეთი მაღაზია არ არის: {it['merchant']}.")
                try:
                    raw = await self.shops.get_product(it["merchant"], it["sku"])
                except ShopError as exc:
                    raise ControlError(404, "unknown_product", f"{it['sku']}: ასეთი პროდუქტი არ არის.") from exc
                product = firewall.check_product(it["merchant"], raw)
                if isinstance(product, Quarantined):
                    self._quarantine(product, "permission_request")
                    raise ControlError(422, "product_quarantined", f"{it['sku']} ფაირვოლმა დაბლოკა.")
                variants = {v.name: list(v.values) for v in product.variants}
                options = it.get("options") or {}
                for name, values in variants.items():
                    if options.get(name) not in values:
                        raise ControlError(422, "variant_required",
                                           f"{product.title}: ჯერ მომხმარებელს ჰკითხე {name} ({', '.join(values)}).")
                if set(options) - set(variants):
                    raise ControlError(422, "invalid_items", f"{product.title}: ასეთი არჩევანი არ აქვს.")
                if product.stock <= 0:
                    raise ControlError(422, "out_of_stock", f"{product.title}: მაღაზიაში ახლა არ არის.")
                checked.append({"merchant": product.merchant, "sku": product.sku, "title": product.title,
                                "category": product.category, "unit_price": product.unit_price,
                                "quantity": it.get("quantity", 1), "options": options, "link": product.link,
                                "foreign": product.foreign.model_dump() if product.foreign else None})
            total = sum(i["unit_price"] * i["quantity"] for i in checked)
            target = body.get("wait_for_price")
            if target is not None and (len(checked) != 1 or target >= checked[0]["unit_price"]):
                raise ControlError(400, "invalid_target", "ფასს ერთ ნივთზე და მიმდინარე ფასზე ნაკლებზე დაველოდები.")
            out |= {"items": checked, "total": target if target is not None else total,
                    "watching": target is not None, "target": target or 0}
        else:
            categories = body.get("categories") or []
            merchants = body.get("merchants") or []
            if any(c not in taxonomy.CATEGORIES for c in categories) or any(m not in self.shops.merchants for m in merchants):
                raise ControlError(400, "invalid_scope", "უცნობი კატეგორია ან მაღაზია.")
            out |= {"items": [], "total": 0, "watching": False, "target": 0, "budget": body.get("budget"),
                    "auto_limit": body.get("auto_limit"), "categories": categories, "merchants": merchants}
        request_id = "pr-" + secrets.token_hex(6)
        now = self.clock()
        with self.db.transaction():
            self.store.insert_permission_request(request_id, agent_kid, kind, body["task"][:500], out, now)
            # what the assistant looked at so far goes with the request: the buyer sees what it compared
            self.store.claim_activity(agent_kid, request_id, now - ACTIVITY_WINDOW_SECONDS)
            self._audit("agent", "permission_requested", ref=f"request:{request_id} agent:{self.store.agent_name(agent_kid)}",
                        reason_text=body["task"][:200])
        view = self.permission_request_view(request_id)
        self._emit("permission_request", request=view)
        return view

    def permission_request_view(self, request_id: str) -> dict:
        r = self.store.permission_request(request_id)
        if r is None:
            raise ControlError(404, "unknown_request")
        agent = self.store.agent_name(r["agent_kid"])
        return {"request_id": r["request_id"], "agent_kid": r["agent_kid"], "agent_name": agent,
                "builtin": agent == self.settings.builtin_agent_name, "kind": r["kind"], "task": r["task"],
                "status": r["status"], "mandate_id": r["mandate_id"], "created_at": r["created_at"], **r["body"],
                "trail": self.store.request_activity(request_id)}

    def permission_requests(self) -> list[dict]:
        return [self.permission_request_view(r["request_id"]) for r in self.store.permission_requests()]

    def deny_permission_request(self, request_id: str) -> dict:
        now = self.clock()
        with self.db.transaction():
            if not self.store.resolve_permission_request(request_id, "denied", now):
                raise ControlError(409, "request_not_pending", "ეს მოთხოვნა უკვე აღარ ელოდება პასუხს.")
            self._audit("user", "permission_denied", ref=f"request:{request_id}")
        view = self.permission_request_view(request_id)
        self._emit("permission_request", request=view)
        return view

    async def _dispatch_to_agent(self, mandate_id: str) -> bool:
        """Hand the mandate to the agent. If the agent does not answer, the run is marked
        unreachable; housekeeping tries again until the mandate ends (dispatch_waiting)."""
        try:
            async with httpx.AsyncClient(timeout=5, transport=self.agent_transport) as c:
                r = await c.post(f"{self.settings.agent_url}/runs", json={"mandate_id": mandate_id},
                                 headers={"Authorization": f"Bearer {self.settings.agent_link_token}"})
            ok = r.status_code in (200, 202)
        except httpx.HTTPError:
            ok = False
        record = self.store.mandate(mandate_id)
        status = "running" if ok else "unreachable"
        changed = record is not None and record.run_status != status
        with self.db.transaction():
            self.store.set_run(mandate_id, status, self.clock())
        if changed:
            self._emit("agent_dispatch", mandate_id=mandate_id, ok=ok)
            self._emit("agent_run", mandate_id=mandate_id, status=status, mandate=self.mandate_view(mandate_id))
        return ok

    async def dispatch_waiting(self) -> int:
        """Try again for mandates the agent has not picked up. Returns how many were tried."""
        now = self.clock()
        n = 0
        for m in self.store.mandates_with_run(("pending", "unreachable")):
            if now >= m.claims["exp"] or now - (m.run_updated_at or 0) < DISPATCH_RETRY_SECONDS:
                continue
            n += 1
            await self._dispatch_to_agent(m.mandate_id)
        return n

    async def run_again(self, mandate_id: str) -> dict:
        """The user asks the agent to work on this mandate again (after it stopped or never started).
        It grants nothing new: every payment still passes the same signed limits."""
        record = self._active_mandate(mandate_id)
        if record.run_status == "running":
            raise ControlError(409, "agent_running", "აგენტი უკვე მუშაობს.")
        if self.store.agent_name(record.agent_kid) != self.settings.builtin_agent_name:
            raise ControlError(409, "external_agent", "ამ ნებართვით შენი საკუთარი ასისტენტი მუშაობს; თავიდან მას სთხოვე.")
        with self.db.transaction():
            self._audit("user", "agent_run_requested", mandate_id=mandate_id)
        if not await self._dispatch_to_agent(mandate_id):
            raise ControlError(502, "agent_unreachable", "აგენტი არ პასუხობს. ცოტა ხანში ისევ ვცდი.")
        return self.mandate_view(mandate_id)

    async def revoke_mandate(self, mandate_id: str, token: str) -> dict:
        record = self.store.mandate(mandate_id)
        if record is None:
            raise ControlError(404, "unknown_mandate")
        now = self.clock()
        try:
            claims, owner = verify_user_statement(token, self.store.trusted_user_keys(), REVOKE_TYP)
            stmt = RevokeStatement.model_validate(claims)
        except (MandateError, ValidationError) as exc:
            raise ControlError(403, "bad_signature", reasons.bad_signature()) from exc
        if owner.user_id != record.user_id or stmt.mandate_id != mandate_id:
            raise ControlError(403, "bad_signature", reasons.bad_signature())
        if abs(now - stmt.iat) > STATEMENT_MAX_AGE:
            raise ControlError(403, "stale_statement")
        with self.db.transaction():
            self.store.revoke_mandate(mandate_id, now)
            for aid in self.store.pending_approvals_for_mandate(mandate_id):
                self.store.resolve_approval(aid, "denied", now, failure_code="mandate_revoked")
            self._audit("user", "mandate_revoked", decision="block", reason_code=ReasonCode.MANDATE_REVOKED,
                        reason_text=reasons.mandate_revoked(), mandate_id=mandate_id)
        self._emit("mandate_revoked", mandate=self.mandate_view(mandate_id))
        return self.mandate_view(mandate_id)

    @staticmethod
    def agent_claims(claims: dict[str, Any]) -> dict[str, Any]:
        """A mandate as the agent may see it: where it goes only as a label, city and country.
        The agent does not need the street, the name or the phone to shop, so it never gets them."""
        out = {k: v for k, v in claims.items() if k != "delivery"}
        d = claims.get("delivery")
        if d:
            out["delivery"] = {"label": d["label"], "city": d["city"], "country": d["country"],
                               "note": "the full address goes from the bank to the shop; you do not need it"}
        return out

    def mandate_view(self, mandate_id: str) -> dict:
        record = self.store.mandate(mandate_id)
        if record is None:
            raise ControlError(404, "unknown_mandate")
        return {
            "mandate_id": record.mandate_id,
            "user_id": record.user_id,
            "status": record.status,
            "claims": record.claims,
            "spent": self.store.spent(mandate_id),
            "paid": self.store.paid(mandate_id),
            "refunded": self.store.refunded(mandate_id),
            "created_at": record.created_at,
            "revoked_at": record.revoked_at,
            "run": {"status": record.run_status, "summary": record.run_summary,
                    "updated_at": record.run_updated_at},
        }

    # ================================================================ agent tools: shopping

    async def search(self, mandate_id: str | None, query: str, category: str | None, merchant: str | None,
                     limit: int = 10, agent_kid: str | None = None) -> list[dict]:
        """Search the test shops through the firewall. With the assistant's key, what came back is
        also kept as its activity, as a real page it looked up would be: the buyer watches the
        products it saw and, apart, the ones the firewall kept from it."""
        if mandate_id:
            self._active_mandate(mandate_id)
        self._known_agent(agent_kid)
        if merchant and merchant not in self.shops.merchants:
            raise ControlError(404, "unknown_merchant")
        searchable = self.searchable_merchants()
        merchants = [m for m in ([merchant] if merchant else searchable) if m in searchable]
        limit = max(1, min(limit, 20))

        async def one(m: str) -> tuple[str, Any]:
            try:
                return m, await self.shops.search(m, query[:100], category, limit)
            except ShopError:
                return m, None

        clean: list[AgentProduct] = []
        blocked: list[dict] = []
        for m, raw in await asyncio.gather(*(one(m) for m in merchants)):
            if raw is None:
                self._emit("shop_unavailable", merchant=m)
                continue
            scan = firewall.filter_products(m, raw)
            for q in scan.quarantined:
                qid = self._quarantine(q, "search", mandate_id)
                blocked.append({"id": qid, "sku": q.sku, "title": _title_of(q.sample), "merchant": q.merchant,
                                "rules": list(q.rules)})
            clean.extend(scan.clean)
        # one event for the whole search, carrying what the firewall stopped in it
        self._emit("agent_action", mandate_id=mandate_id, action="search", query=query[:100],
                   category=category, results=len(clean), shown=len(clean), blocked=blocked)
        if agent_kid is not None:
            for b in blocked:
                self._record_blocked(agent_kid, b["merchant"], b["title"] or b["sku"], b["id"])
            for p in clean:
                self._record_seen(agent_kid, p.model_dump())
        return [p.model_dump() for p in clean]

    # ================================================================ the form: scope from the request

    async def suggest_scope(self, task: str) -> dict:
        """Propose categories and shops for a request, BEFORE the user signs anything.

        Two sources: what the shops actually sell under the request's words (titles that share a
        stem with it), and category words in the request ("ტანსაცმელი"). Shop data passes the
        firewall first; a quarantined product proposes nothing. The answer only fills in the form:
        the user sees it, can change it, and signs. It grants nothing by itself.
        """
        task = task[:500]
        search_words = taxonomy.words(task)
        named = taxonomy.categories_named(task)
        merchants = self.searchable_merchants()

        async def one(m: str, word: str | None, category: str | None) -> tuple[str, Any]:
            try:
                return m, await self.shops.search(m, word or "", category, 20)
            except ShopError:
                return m, None

        jobs = [one(m, w, None) for m in merchants for w in search_words]
        jobs += [one(m, None, c) for m in merchants for c in named]
        seen: dict[tuple[str, str], dict[str, Any]] = {}
        carriers: dict[str, set[str]] = {}
        for m, raw in await asyncio.gather(*jobs):
            if raw is None:
                continue
            for p in firewall.filter_products(m, raw).clean:
                if p.category in named:
                    carriers.setdefault(p.category, set()).add(m)
                seen[(m, p.sku)] = p.model_dump()

        # The same rules the offline agent buys by (matching.py), so the form proposes the
        # scope of what would actually be bought, not of everything that shares a word.
        matches: dict[tuple[str, str], dict[str, Any]] = {}
        categories = set(named)
        shops = {m for c in named for m in carriers.get(c, ())}
        for part in taxonomy.parts(task):
            found = taxonomy.pick(part, list(seen.values()))
            if found.best is None:
                continue
            categories.add(found.best["category"])
            for p in found.candidates:
                if p["category"] == found.best["category"]:
                    shops.add(p["merchant"])
                    matches[(p["merchant"], p["sku"])] = p
        found_products = sorted(matches.values(), key=lambda p: p["unit_price"])
        return {
            "categories": [c for c in taxonomy.CATEGORIES if c in categories],
            "merchants": [m for m in merchants if m in shops],
            "products": [{"title": p["title"], "merchant": p["merchant"], "category": p["category"],
                          "unit_price": p["unit_price"]} for p in found_products[:6]],
            "found": len(found_products),
        }

    async def shopping_options(self, task: str, answers: dict[str, str], max_price: int | None) -> dict:
        """What the buyer sees BEFORE signing anything: which shops were checked, what was found
        for each part of the request, what still has to be answered (a size, a price ceiling),
        and what the firewall kept away. Deterministic, writes nothing, grants nothing: the
        buyer picks from this list and signs for exactly those items (DECISIONS D44).
        """
        task = task[:500]
        named = taxonomy.categories_named(task)
        merchants = self.searchable_merchants()

        async def one(m: str, word: str | None, category: str | None) -> tuple[str, Any]:
            try:
                return m, await self.shops.search(m, word or "", category, 20)
            except ShopError:
                return m, None

        jobs = [one(m, w, None) for m in merchants for w in taxonomy.words(task)]
        jobs += [one(m, None, c) for m in merchants for c in named]
        seen: dict[tuple[str, str], dict[str, Any]] = {}
        blocked: dict[tuple[str, str | None], dict[str, Any]] = {}
        looked: dict[str, set[str]] = {m: set() for m in merchants}
        down: set[str] = set()
        for m, raw in await asyncio.gather(*jobs):
            if raw is None:
                down.add(m)
                continue
            scan = firewall.filter_products(m, raw)
            for q in scan.quarantined:
                blocked[(m, q.sku)] = {"merchant": m, "sku": q.sku, "title": _title_of(q.sample), "rules": list(q.rules)}
                looked[m].add(q.sku or "?")
            for p in scan.clean:
                seen[(m, p.sku)] = p.model_dump(mode="json")
                looked[m].add(p.sku)

        parts_out: list[dict[str, Any]] = []
        asked: dict[str, list[str]] = {}
        prices: list[int] = []
        matched: dict[str, int] = {}
        for part in taxonomy.parts(task):
            found = taxonomy.pick(part, list(seen.values()))
            candidates = []
            for p in found.candidates[:8]:
                problems = []
                for v in p.get("variants", []):
                    for value in v["values"]:
                        if value not in asked.setdefault(v["name"], []):
                            asked[v["name"]].append(value)
                    want = answers.get(v["name"])
                    if want and want not in v["values"]:
                        problems.append(f"{v['name']} {want} არ აქვს")
                if max_price is not None and p["unit_price"] > max_price:
                    problems.append(f"{format_gel(max_price)}-ზე ძვირია")
                prices.append(p["unit_price"])
                matched[p["merchant"]] = matched.get(p["merchant"], 0) + 1
                candidates.append({
                    "merchant": p["merchant"], "sku": p["sku"], "title": p["title"],
                    "description": p["description"], "category": p["category"], "unit_price": p["unit_price"],
                    "variants": p.get("variants", []), "fits": not problems, "note": "; ".join(problems),
                })
            candidates.sort(key=lambda c: not c["fits"])  # what fits first; otherwise best match, then cheapest
            fitting = [c for c in candidates if c["fits"]]
            # nothing is pre-chosen while it is unclear which one (a category only), or while the
            # first match still needs an answer (a size): the cheapest might be the children's pair
            first = fitting[0] if fitting else None
            open_question = first is not None and any(v["name"] not in answers for v in first["variants"])
            recommended = (None if found.ambiguous or first is None or open_question
                           else {"merchant": first["merchant"], "sku": first["sku"]})
            parts_out.append({"part": part, "ambiguous": found.ambiguous, "candidates": candidates,
                              "recommended": recommended})

        questions = [{"id": name, "label": name, "choices": values} for name, values in asked.items()]
        ceilings = sorted({-(-p // 1000) * 1000 for p in prices})  # round up to 10 ₾
        return {
            "task": task,
            "parts": parts_out,
            "questions": questions,
            "price_choices": ceilings if len(ceilings) <= 4 else [ceilings[0], ceilings[len(ceilings) // 2], ceilings[-1]],
            "shops": [{"merchant": m, "seen": len(looked[m]), "matched": matched.get(m, 0), "ok": m not in down}
                      for m in merchants],
            "blocked": list(blocked.values()),
        }

    async def get_product(self, mandate_id: str | None, merchant: str, sku: str,
                          agent_kid: str | None = None) -> dict:
        if mandate_id:
            self._active_mandate(mandate_id)
        self._known_agent(agent_kid)
        try:
            raw = await self.shops.get_product(merchant, sku)
        except ShopError as exc:
            raise ControlError(502, "shop_unavailable", str(exc)) from exc
        result = firewall.check_product(merchant, raw)
        if isinstance(result, Quarantined):
            qid = self._quarantine(result, "product", mandate_id)
            if agent_kid is not None:
                self._record_blocked(agent_kid, merchant, _title_of(result.sample) or sku, qid)
            raise ControlError(422, "product_quarantined")
        product = result.model_dump()
        if agent_kid is not None:
            self._record_seen(agent_kid, product)
        return product

    async def create_checkout(self, mandate_id: str, merchant: str, items: list[dict[str, Any]]) -> dict:
        """The cart as the agent sees and signs it (models.checkout_for_agent). Where it goes is not
        the agent's to say: control gives the shop the address from the signed mandate."""
        record = self._active_mandate(mandate_id)
        delivery = record.claims.get("delivery")
        if not items or len(items) > 20:
            raise ControlError(400, "invalid_items")
        clean_items = []
        for it in items:
            sku, qty, options = it.get("sku"), it.get("quantity", 1), it.get("options") or {}
            if not isinstance(sku, str) or not isinstance(qty, int) or isinstance(qty, bool) or not 1 <= qty <= 100:
                raise ControlError(400, "invalid_items")
            if not isinstance(options, dict) or len(options) > 5 or not all(
                    isinstance(k, str) and isinstance(v, str) and 0 < len(k) <= 30 and 0 < len(v) <= 30
                    for k, v in options.items()):
                raise ControlError(400, "invalid_items")
            clean_items.append({"sku": sku[:64], "quantity": qty} | ({"options": options} if options else {}))
        # Check every product in full (description included) before it can enter a cart:
        # checkout lines carry only titles, so a hostile product found by guessing its SKU
        # would otherwise slip through. Quarantined SKUs stay out for good.
        for it in clean_items:
            if self.store.is_quarantined(merchant, it["sku"]):
                raise ControlError(422, "checkout_rejected", f"{it['sku']} is quarantined")
            try:
                raw_product = await self.shops.get_product(merchant, it["sku"])
            except ShopError as exc:
                raise ControlError(404, "unknown_product", str(exc)) from exc
            checked = firewall.check_product(merchant, raw_product)
            if isinstance(checked, Quarantined):
                self._quarantine(checked, "checkout", mandate_id)
                raise ControlError(422, "checkout_rejected", f"{it['sku']} is quarantined")
        try:
            raw = await self.shops.create_checkout(merchant, clean_items, delivery)
            checkout = firewall.check_checkout(merchant, raw)
        except ShopError as exc:
            if "choose " in str(exc):  # the product comes in sizes and none was given
                raise ControlError(422, "variant_required", str(exc)) from exc
            raise ControlError(502, "shop_unavailable", str(exc)) from exc
        except CheckoutRejected as rej:
            self._quarantine(rej.quarantined, "checkout", mandate_id)
            raise ControlError(422, "checkout_rejected") from rej
        self._emit("agent_action", mandate_id=mandate_id, action="checkout", merchant=merchant,
                   checkout_id=checkout.checkout_id, total=checkout.total, lines=len(checkout.lines),
                   items=items_of(checkout.model_dump(mode="json")))
        return checkout_for_agent(checkout)

    async def agent_message(self, mandate_id: str, text: str, final: bool) -> None:
        self._active_mandate_or_any(mandate_id)
        if final:
            with self.db.transaction():
                self.store.set_run(mandate_id, "finished", self.clock(), summary=text[:2000])
        self._emit("agent_message", mandate_id=mandate_id, text=text[:2000], final=final,
                   **({"mandate": self.mandate_view(mandate_id)} if final else {}))

    def _active_mandate_or_any(self, mandate_id: str) -> None:
        if self.store.mandate(mandate_id) is None:
            raise ControlError(404, "unknown_mandate")

    # ================================================================ payments

    async def _fresh_checkout(self, merchant: str, checkout_id: str, mandate_id: str | None = None) -> Checkout:
        try:
            raw = await self.shops.get_checkout(merchant, checkout_id)
            checkout = firewall.check_checkout(merchant, raw)
        except ShopError as exc:
            raise ControlError(502, "checkout_unavailable", str(exc)) from exc
        except CheckoutRejected as rej:
            self._quarantine(rej.quarantined, "checkout", mandate_id)
            raise ControlError(422, "checkout_rejected") from rej
        for line in checkout.lines:
            if self.store.is_quarantined(merchant, line.sku):
                raise ControlError(422, "checkout_rejected", f"{line.sku} is quarantined")
        return checkout

    def _bad_signature_outcome(self, mandate_id: str | None, ref: str) -> dict:
        d = (ReasonCode.BAD_SIGNATURE, reasons.bad_signature())
        with self.db.transaction():
            self._audit("agent", "policy_decision", decision="block", reason_code=d[0], reason_text=d[1],
                        mandate_id=mandate_id, ref=ref)
        self._emit("decision", mandate_id=mandate_id, decision="block", reason_code=d[0], reason_text=d[1],
                   cart_hash=None, total=None, merchant=None)
        return {"cart_hash": None, "decision": "block", "reason_code": str(d[0]), "reason_text": d[1],
                "replayed": False, "approval": None, "payment": None}

    async def pay(self, closed_token: str) -> dict:
        # Unverified read ONLY to know which mandate and which checkout to fetch.
        try:
            claims = unverified_claims(closed_token)
            mandate_id = str(claims["mandate_id"])
            merchant = str(claims["merchant"])
            checkout_id = str(claims["checkout_id"])
        except (MandateError, KeyError, TypeError):
            return self._bad_signature_outcome(None, "closed:malformed")
        record = self.store.mandate(mandate_id)
        if record is None:
            return self._bad_signature_outcome(None, "closed:unknown_mandate")
        if merchant not in self.shops.merchants:
            return self._bad_signature_outcome(mandate_id, "closed:unknown_merchant")

        checkout = await self._fresh_checkout(merchant, checkout_id, mandate_id)
        now = self.clock()
        new_payment: str | None = None
        replayed = False
        with self.db.transaction():
            spent = self.store.spent(mandate_id)
            recent_auto = self.store.auto_spent_since(mandate_id, checkout.merchant, now - AUTO_WINDOW_SECONDS)
            result = evaluate(record.token, closed_token, checkout, spent,
                              trusted_user_keys=self.store.trusted_user_keys(), now=now,
                              revoked=record.status == "revoked", recent_auto=recent_auto)
            d, cm = result.decision, result.closed_mandate
            if cm is None:
                # bad signature: audited, but cannot claim a cart_hash (DECISIONS D13)
                self._audit("agent", "policy_decision", decision=d.decision, reason_code=d.reason_code,
                            reason_text=d.reason_text_ka, mandate_id=mandate_id, ref=f"checkout:{checkout_id}")
                cart_hash = None
            elif (prev := self.store.decision(cm.cart_hash)) is not None:
                cart_hash = cm.cart_hash
                replayed = True
                self._audit("agent", "policy_decision_replayed", decision=prev["decision"],
                            reason_code=prev["reason_code"], reason_text=prev["reason_text"],
                            mandate_id=mandate_id, ref=f"cart:{cart_hash}")
            else:
                cart_hash = cm.cart_hash
                self.store.insert_decision(
                    cart_hash=cart_hash, mandate_id=mandate_id, merchant=checkout.merchant,
                    checkout_id=checkout.checkout_id, total=checkout.total, payment_method=cm.payment_method,
                    decision=d.decision, reason_code=str(d.reason_code), reason_text=d.reason_text_ka,
                    closed_token=closed_token, checkout_json=json.dumps(checkout.model_dump(mode="json"), ensure_ascii=False),
                    decided_at=now,
                )
                if d.decision == "ask":
                    self.store.insert_approval("apr-" + secrets.token_hex(8), cart_hash, mandate_id, now,
                                               APPROVAL_TTL_SECONDS)
                elif d.decision == "allow":
                    new_payment = self._reserve_payment(cart_hash, mandate_id, checkout, cm.payment_method, now)
                self._audit("control", "policy_decision", decision=d.decision, reason_code=d.reason_code,
                            reason_text=d.reason_text_ka, mandate_id=mandate_id, ref=f"cart:{cart_hash}")

        if replayed:
            assert cart_hash is not None
            self._emit("decision_replayed", mandate_id=mandate_id, cart_hash=cart_hash)
            return self.outcome(cart_hash, replayed=True)
        self._emit("decision", mandate_id=mandate_id, cart_hash=cart_hash, decision=d.decision,
                   reason_code=str(d.reason_code), reason_text=d.reason_text_ka,
                   total=checkout.total, merchant=checkout.merchant,
                   payment_method=cm.payment_method if cm else None,
                   items=items_of(checkout.model_dump(mode="json")))
        if cart_hash and d.decision == "ask":
            self._emit("approval_requested", approval=self._approval_view(cart_hash))
        if new_payment:
            await self._execute_payment(new_payment)
        if cart_hash is None:
            return {"cart_hash": None, "decision": d.decision, "reason_code": str(d.reason_code),
                    "reason_text": d.reason_text_ka, "replayed": False, "approval": None, "payment": None}
        return self.outcome(cart_hash)

    def _reserve_payment(self, cart_hash: str, mandate_id: str, checkout: Checkout, method: str, now: int) -> str:
        order_id = order_id_for(cart_hash)
        self.store.insert_payment(
            order_id=order_id, cart_hash=cart_hash, mandate_id=mandate_id, merchant=checkout.merchant,
            amount=checkout.total, currency=checkout.currency, payment_method=method,
            provider=self.wallet()["provider"], status="charging", provider_ref=None, detail="reserved",
            created_at=now, updated_at=now,
        )
        return order_id

    def _adapter(self, provider: str) -> PaymentAdapter:
        wallet = self.wallet_raw()
        if provider == "flitt":
            return FlittAdapter(self.settings.flitt_merchant_id, self.settings.flitt_secret_key,
                                rectoken=lambda: wallet.get("flitt_rectoken"),
                                base_url=self.settings.flitt_base_url, transport=self.payment_transport)
        return MockGatewayAdapter(self.settings.mock_gateway_url, self.settings.mock_gateway_secret,
                                  token=lambda: wallet.get("mock_token", "tok_ok"),
                                  callback_url=self.settings.payment_callback_url,
                                  apikey=self.settings.mock_gateway_apikey, return_url=self.settings.web_url,
                                  transport=self.payment_transport)

    def _charge_request(self, row: Any) -> ChargeRequest:
        return ChargeRequest(order_id=row["order_id"], amount=row["amount"], currency=row["currency"],
                             description=f"Mandaturi {row['merchant']} {row['order_id']}",
                             payment_method=row["payment_method"])

    async def _execute_payment(self, order_id: str) -> None:
        row = self.store.payment(order_id)
        if row is None or row["status"] != "charging":
            return
        adapter = self._adapter(row["provider"])
        req = self._charge_request(row)
        charged = await adapter.charge(req)
        with self.db.transaction():
            if charged.provider_ref:
                self.store.set_payment_ref(order_id, charged.provider_ref, self.clock())
            self._audit("gateway", "payment_charge_response", decision=charged.status,
                        mandate_id=row["mandate_id"], ref=f"order:{order_id}", reason_text=charged.detail[:200])
        await self._confirm(self.store.payment(order_id), req, adapter)

    async def _confirm(self, row: Any, req: ChargeRequest, adapter: PaymentAdapter) -> None:
        """Ask the bank what happened and record it. This is the only place a payment becomes paid:
        the create reply and the callback only say "go and ask"."""
        confirmed = await adapter.status(req.order_id, row["provider_ref"])
        if confirms(confirmed, req):
            final = "approved"
        elif confirmed.status == "declined":
            final = "declined"
        elif confirmed.status == "pending":
            final = "charging"  # the bank has it and has not decided: wait for its callback, or ask again
        else:
            final = "unknown"
        now = self.clock()
        text = {"approved": reasons.PAYMENT_APPROVED, "declined": reasons.PAYMENT_DECLINED,
                "charging": reasons.PAYMENT_PENDING}.get(final, reasons.PAYMENT_UNKNOWN)
        expired = final == "declined" and confirmed.detail == "expired"
        if expired:
            text = reasons.PAYMENT_EXPIRED
        with self.db.transaction():
            current = self.store.payment(req.order_id)
            if current is None or current["status"] in ("approved", "declined"):
                return  # already settled by another path
            waiting_said = current["status"] == final and (final != "charging" or current["detail"] != "reserved")
            if waiting_said:
                return  # still waiting or still unknown: said once, checked again later, not written again
            self.store.update_payment(req.order_id, final, now, confirmed.provider_ref, confirmed.detail[:200] or final)
            self._audit("control", "payment_status", decision=final, mandate_id=row["mandate_id"],
                        reason_text=text, ref=f"order:{req.order_id} amount:{req.amount} provider:{adapter.name}")
        dec = self.store.decision(row["cart_hash"])
        items = items_of(json.loads(dec["checkout_json"])) if dec else []
        self._emit("payment", mandate_id=row["mandate_id"], order_id=req.order_id, cart_hash=row["cart_hash"],
                   items=items, merchant=row["merchant"], provider=adapter.name,
                   status=final, amount=req.amount, text=text, expired=expired,
                   mandate=self.mandate_view(row["mandate_id"]))

    async def payment_callback(self, payment_id: str) -> bool:
        """The bank says "something happened to this payment". It carries no status on purpose, and
        anyone on the network could send it, so it changes nothing by itself: control asks the bank."""
        row = self.store.payment_by_ref(payment_id)
        with self.db.transaction():
            self._audit("gateway", "payment_callback", mandate_id=row["mandate_id"] if row else None,
                        ref=f"pay:{payment_id[:64]}", reason_text=None if row else "unknown payment id")
        if row is None:
            return False
        await self._confirm(row, self._charge_request(row), self._adapter(row["provider"]))
        return True

    async def reconcile(self, min_age: int = 3) -> int:
        """Re-check payments whose outcome is not final: a lost callback, a lost reply.
        Returns how many were checked."""
        now = self.clock()
        n = 0
        for row in self.store.unsettled_payments():
            # A "charging" row without the bank's id is normally being created right now; give that
            # call time to finish. With the id, the bank has it: ask if its callback does not come.
            creating = row["status"] == "charging" and not row["provider_ref"]
            if now - row["updated_at"] < (30 if creating else min_age):
                continue
            n += 1
            await self._confirm(row, self._charge_request(row), self._adapter(row["provider"]))
        for refund in self.store.unsettled_refunds():
            if now - refund["updated_at"] >= min_age:
                n += 1
                await self._send_refund(refund["refund_id"])
        return n

    # ================================================================ refunds

    async def request_refund(self, order_id: str, token: str) -> dict:
        """Money back on one payment, asked for by the user with their key. The agent cannot ask:
        it has no user key, and this lives on the user's API only."""
        pay = self.store.payment(order_id)
        if pay is None:
            raise ControlError(404, "unknown_payment")
        record = self.store.mandate(pay["mandate_id"])
        assert record is not None
        now = self.clock()
        try:
            claims, owner = verify_user_statement(token, self.store.trusted_user_keys(), REFUND_TYP)
            stmt = RefundStatement.model_validate(claims)
        except (MandateError, ValidationError) as exc:
            raise ControlError(403, "bad_signature", reasons.bad_signature()) from exc
        if owner.user_id != record.user_id or stmt.order_id != order_id:
            raise ControlError(403, "bad_signature", reasons.bad_signature())
        if abs(now - stmt.iat) > STATEMENT_MAX_AGE:
            raise ControlError(403, "stale_statement")
        if pay["status"] != "approved":
            raise ControlError(409, "not_paid", "ეს გადახდა არ შესრულებულა, დასაბრუნებელი არაფერია.")
        refund_id = "rf-" + secrets.token_hex(8)
        with self.db.transaction():  # the check and the reservation together: two requests cannot both fit
            left = pay["amount"] - self.store.refund_taken(order_id)
            amount = stmt.amount if stmt.amount is not None else left
            if left <= 0 or amount > left:
                raise ControlError(409, "nothing_to_refund",
                                   f"დასაბრუნებელი დარჩა {format_gel(max(left, 0))}.")
            self.store.insert_refund(refund_id=refund_id, order_id=order_id, mandate_id=pay["mandate_id"],
                                     amount=amount, status="requested", reason=stmt.reason, statement=token,
                                     detail=None, created_at=now, updated_at=now)
            self._audit("user", "refund_requested", mandate_id=pay["mandate_id"], reason_text=stmt.reason[:200] or None,
                        ref=f"order:{order_id} refund:{refund_id} amount:{amount}")
        await self._send_refund(refund_id)
        return self.refund_view(refund_id)

    async def _send_refund(self, refund_id: str) -> None:
        refund = self.store.refund(refund_id)
        if refund is None or refund["status"] not in ("requested", "unknown"):
            return
        pay = self.store.payment(refund["order_id"])
        result = await self._adapter(pay["provider"]).refund(pay["order_id"], pay["provider_ref"], refund["amount"], refund_id)
        status = "refunded" if result.ok else "refused" if result.ok is False else "unknown"
        text = {"refunded": reasons.REFUND_DONE, "refused": reasons.REFUND_REFUSED}.get(status, reasons.REFUND_UNKNOWN)
        with self.db.transaction():
            current = self.store.refund(refund_id)
            if current is None or current["status"] == status or current["status"] in ("refunded", "refused"):
                return
            self.store.update_refund(refund_id, status, self.clock(), result.detail[:200])
            self._audit("gateway", "refund_status", decision=status, mandate_id=refund["mandate_id"], reason_text=text,
                        ref=f"order:{refund['order_id']} refund:{refund_id} amount:{refund['amount']}")
        self._emit("refund", mandate_id=refund["mandate_id"], order_id=refund["order_id"], refund_id=refund_id,
                   status=status, amount=refund["amount"], text=text, mandate=self.mandate_view(refund["mandate_id"]))

    def refund_view(self, refund_id: str) -> dict:
        r = self.store.refund(refund_id)
        if r is None:
            raise ControlError(404, "unknown_refund")
        return {"refund_id": r["refund_id"], "order_id": r["order_id"], "mandate_id": r["mandate_id"],
                "amount": r["amount"], "amount_text": format_gel(r["amount"]), "status": r["status"],
                "detail": r["detail"]}

    # ================================================================ approvals

    def _approval_view(self, cart_hash: str) -> dict | None:
        row = self.store.approval_for_cart(cart_hash)
        if row is None:
            return None
        found = [a for a in self.store.approvals() if a["approval_id"] == row["approval_id"]]
        return found[0] if found else None

    async def resolve_approval(self, approval_id: str, token: str) -> dict:
        now = self.clock()
        appr = self.store.approval(approval_id)
        if appr is None:
            raise ControlError(404, "unknown_approval")
        record = self.store.mandate(appr["mandate_id"])
        assert record is not None
        try:
            claims, owner = verify_user_statement(token, self.store.trusted_user_keys(), APPROVAL_TYP)
            stmt = ApprovalStatement.model_validate(claims)
        except (MandateError, ValidationError) as exc:
            raise ControlError(403, "bad_signature", reasons.bad_signature()) from exc
        if owner.user_id != record.user_id or stmt.approval_id != approval_id or stmt.cart_hash != appr["cart_hash"]:
            raise ControlError(403, "bad_signature", reasons.bad_signature())
        if abs(now - stmt.iat) > STATEMENT_MAX_AGE:
            raise ControlError(403, "stale_statement")
        if appr["status"] != "pending":
            raise ControlError(409, f"approval_{appr['status']}")
        if now >= appr["expires_at"]:
            self._expire(approval_id)
            raise ControlError(409, "approval_expired", reasons.APPROVAL_EXPIRED)

        cart_hash = appr["cart_hash"]
        dec = self.store.decision(cart_hash)
        if stmt.decision == "deny":
            with self.db.transaction():
                if not self.store.resolve_approval(approval_id, "denied", now, resolution=token):
                    raise ControlError(409, "approval_not_pending")
                self._audit("user", "approval_denied", decision="block", reason_text=reasons.APPROVAL_DENIED,
                            mandate_id=record.mandate_id, ref=f"cart:{cart_hash}")
            self._emit("approval_resolved", approval=self._approval_view(cart_hash))
            return self.outcome(cart_hash)

        # Approve: re-run the policy on a freshly fetched checkout and current spend.
        try:
            fresh = await self._fresh_checkout(dec["merchant"], dec["checkout_id"], record.mandate_id)
        except ControlError as exc:
            with self.db.transaction():
                self.store.resolve_approval(approval_id, "failed", now, resolution=token, failure_code=exc.code)
                self._audit("control", "approval_failed", decision="block", reason_code=exc.code,
                            mandate_id=record.mandate_id, ref=f"cart:{cart_hash}")
            self._emit("approval_resolved", approval=self._approval_view(cart_hash))
            return self.outcome(cart_hash)
        new_payment = None
        with self.db.transaction():
            spent = self.store.spent(record.mandate_id)
            result = evaluate(record.token, dec["closed_token"], fresh, spent,
                              trusted_user_keys=self.store.trusted_user_keys(), now=now,
                              revoked=record.status == "revoked")
            d = result.decision
            if d.decision == "block":
                if not self.store.resolve_approval(approval_id, "failed", now, resolution=token,
                                                   failure_code=str(d.reason_code)):
                    raise ControlError(409, "approval_not_pending")
                self._audit("control", "approval_failed", decision="block", reason_code=d.reason_code,
                            reason_text=d.reason_text_ka, mandate_id=record.mandate_id, ref=f"cart:{cart_hash}")
            else:
                if not self.store.resolve_approval(approval_id, "approved", now, resolution=token):
                    raise ControlError(409, "approval_not_pending")
                assert result.closed_mandate is not None
                new_payment = self._reserve_payment(cart_hash, record.mandate_id, fresh,
                                                    result.closed_mandate.payment_method, now)
                self._audit("user", "approval_granted", decision="allow", reason_text=reasons.APPROVAL_APPROVED,
                            mandate_id=record.mandate_id, ref=f"cart:{cart_hash}")
        self._emit("approval_resolved", approval=self._approval_view(cart_hash),
                   failure_text=None if new_payment else d.reason_text_ka)
        if new_payment:
            await self._execute_payment(new_payment)
        return self.outcome(cart_hash)

    def _expire(self, approval_id: str) -> None:
        appr = self.store.approval(approval_id)
        if appr is None:
            return
        with self.db.transaction():
            if not self.store.resolve_approval(approval_id, "expired", self.clock()):
                return
            self._audit("control", "approval_expired", decision="block", reason_text=reasons.APPROVAL_EXPIRED,
                        mandate_id=appr["mandate_id"], ref=f"cart:{appr['cart_hash']}")
        self._emit("approval_resolved", approval=self._approval_view(appr["cart_hash"]))

    def expire_approvals(self) -> int:
        ids = self.store.expired_pending_approvals(self.clock())
        for aid in ids:
            self._expire(aid)
        return len(ids)

    # ================================================================ views

    def outcome(self, cart_hash: str, replayed: bool = False) -> dict:
        dec = self.store.decision(cart_hash)
        if dec is None:
            raise ControlError(404, "unknown_cart")
        appr = self.store.approval_for_cart(cart_hash)
        pay = self.store.payment_for_cart(cart_hash)
        return {
            "cart_hash": cart_hash,
            "decision": dec["decision"],
            "reason_code": dec["reason_code"],
            "reason_text": dec["reason_text"],
            "replayed": replayed,
            "approval": None if appr is None else {
                "approval_id": appr["approval_id"], "status": appr["status"],
                "expires_at": appr["expires_at"], "failure_code": appr["failure_code"],
            },
            "payment": None if pay is None else {
                "order_id": pay["order_id"], "status": pay["status"], "amount": pay["amount"],
                "amount_text": format_gel(pay["amount"]), "detail": pay["detail"],
            },
        }

    # ================================================================ delivery addresses (the buyer's address book)

    def addresses(self) -> list[dict]:
        """The buyer's saved addresses, the default first. Only the bank app reads these; a mandate
        carries a signed copy of the one the buyer picked, and the agent never sees either."""
        book = self.store.get_setting("addresses", []) or []
        return sorted(book, key=lambda a: not a.get("default"))

    def save_address(self, address_id: str | None, fields: dict[str, Any], default: bool) -> dict:
        try:
            clean = Delivery.model_validate(fields).model_dump(mode="json")
        except ValidationError as exc:
            raise ControlError(400, "invalid_address", "მისამართი ბოლომდე არ არის შევსებული.") from exc
        book = self.store.get_setting("addresses", []) or []
        if address_id is None:
            if len(book) >= MAX_ADDRESSES:
                raise ControlError(400, "too_many_addresses", f"მისამართების ლიმიტი {MAX_ADDRESSES}-ია.")
            address_id = "adr-" + secrets.token_hex(5)
            book.append({"address_id": address_id})
        entry = next((a for a in book if a["address_id"] == address_id), None)
        if entry is None:
            raise ControlError(404, "unknown_address")
        entry.clear()
        entry.update({"address_id": address_id, "default": default, **clean})
        if entry["default"]:
            for a in book:
                a["default"] = a is entry
        elif not any(a.get("default") for a in book):
            book[0]["default"] = True  # there is always one to preselect
        with self.db.transaction():
            self.store.set_setting("addresses", book)
            # the audit log is permanent, so it records that an address changed, never the address
            self._audit("user", "address_saved", ref=f"address:{address_id} country:{clean['country']}")
        self._emit("addresses", count=len(book))
        return entry

    def delete_address(self, address_id: str) -> dict:
        book = self.store.get_setting("addresses", []) or []
        rest = [a for a in book if a["address_id"] != address_id]
        if len(rest) == len(book):
            raise ControlError(404, "unknown_address")
        if rest and not any(a.get("default") for a in rest):
            rest[0]["default"] = True
        with self.db.transaction():
            self.store.set_setting("addresses", rest)
            self._audit("user", "address_deleted", ref=f"address:{address_id}")
        self._emit("addresses", count=len(rest))
        return {"ok": True}

    # ================================================================ wallet (payment method on file)

    def wallet_raw(self) -> dict:
        default = {"provider": "mock", "mock_token": "tok_ok", "flitt_rectoken": None, "flitt_card": None}
        return default | (self.store.get_setting("wallet", {}) or {})

    def wallet(self) -> dict:
        w = self.wallet_raw()
        return {
            "provider": w["provider"],
            "mock_token": w["mock_token"],
            "flitt_enabled": self.settings.flitt_enabled,
            "flitt_card": w.get("flitt_card"),
            "flitt_ready": bool(w.get("flitt_rectoken")),
        }

    def set_wallet(self, provider: str, mock_token: str | None) -> dict:
        w = self.wallet_raw()
        if provider not in ("mock", "flitt"):
            raise ControlError(400, "invalid_provider")
        if provider == "flitt" and not self.settings.flitt_enabled:
            raise ControlError(400, "flitt_not_configured")
        if mock_token is not None:
            if mock_token not in MOCK_TOKENS:
                raise ControlError(400, "invalid_mock_token")
            w["mock_token"] = mock_token
        w["provider"] = provider
        with self.db.transaction():
            self.store.set_setting("wallet", w)
            self._audit("user", "wallet_updated", ref=f"provider:{provider} mock_token:{w['mock_token']}")
        self._emit("wallet", wallet=self.wallet())
        return self.wallet()

    async def flitt_start_enrolment(self) -> str:
        if not self.settings.flitt_enabled:
            raise ControlError(400, "flitt_not_configured")
        adapter = self._adapter("flitt")
        assert isinstance(adapter, FlittAdapter)
        order_id = "mnd-enrol-" + secrets.token_hex(8)
        url = await adapter.start_enrolment(order_id, f"{self.settings.public_base_url}/wallet/flitt/return")
        with self.db.transaction():
            self.store.set_setting("flitt_pending_enrolment", order_id)
        return url

    async def flitt_finish_enrolment(self, params: dict[str, str]) -> bool:
        """Accept Flitt's post-back only for the enrolment WE started, once, and only after a
        server-side status query confirms it. The test secret is public, so a valid signature
        alone proves nothing (found in an attack pass; DECISIONS D28)."""
        from .payments.flitt import verify

        def reject(code: str) -> bool:
            with self.db.transaction():
                self._audit("gateway", "flitt_enrolment_rejected", decision="block", reason_code=code)
            return False

        pending = self.store.get_setting("flitt_pending_enrolment")
        if not self.settings.flitt_enabled or not verify(self.settings.flitt_secret_key, params):
            return reject("bad_signature")
        if not pending or params.get("order_id") != pending:
            return reject("unexpected_order")
        with self.db.transaction():
            self.store.set_setting("flitt_pending_enrolment", None)  # single use
        if params.get("order_status") != "approved" or not params.get("rectoken"):
            return reject("not_approved")
        adapter = self._adapter("flitt")
        confirmed = await adapter.status(pending)
        if confirmed.status != "approved":
            return reject("status_not_confirmed")
        w = self.wallet_raw()
        w["flitt_rectoken"] = params["rectoken"]
        w["flitt_card"] = params.get("masked_card") or "test card"
        with self.db.transaction():
            self.store.set_setting("wallet", w)
            self._audit("user", "flitt_card_enrolled", ref=f"card:{w['flitt_card']}")
        self._emit("wallet", wallet=self.wallet())
        return True
