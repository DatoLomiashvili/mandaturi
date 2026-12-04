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
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx
from pydantic import ValidationError

from . import firewall, reasons
from .audit import AuditLog
from .config import Settings
from .db import Database
from .events import EventBus
from .firewall import AgentProduct, CheckoutRejected, Quarantined
from .mandates import (
    APPROVAL_TYP,
    ENDORSE_TYP,
    REVOKE_TYP,
    MandateError,
    jwk_thumbprint,
    unverified_claims,
    verify_open_mandate,
    verify_user_statement,
)
from .models import ApprovalStatement, Checkout, EcPublicJwk, KeyEndorsement, RevokeStatement
from .money import format_gel
from .payments import ChargeRequest, PaymentAdapter, confirms
from .payments.flitt import FlittAdapter
from .payments.mock import MockGatewayAdapter
from .policy import evaluate
from .reasons import ReasonCode
from .shops import ShopError, ShopGateway
from .store import Store

APPROVAL_TTL_SECONDS = 10 * 60
STATEMENT_MAX_AGE = 5 * 60  # signed approvals/revocations must be fresh
MOCK_TOKENS = ("tok_ok", "tok_declined", "tok_timeout")


class ControlError(Exception):
    def __init__(self, status: int, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.status = status
        self.code = code
        self.message = message or code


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

    def _quarantine(self, q: Quarantined, context: str) -> None:
        now = self.clock()
        with self.db.transaction():
            qid = self.store.add_quarantine(q.merchant, q.sku, list(q.rules), q.sample, now)
            self._audit(f"shop:{q.merchant}", "firewall_quarantine", decision="block",
                        reason_code=",".join(q.rules), ref=f"quarantine:{qid}",
                        reason_text=f"{context}: {q.sku or '-'}")
        self._emit("firewall_quarantine", id=qid, merchant=q.merchant, sku=q.sku, rules=list(q.rules), context=context)

    # ================================================================ keys

    async def register_user_key(self, user_id: str, jwk: dict[str, Any], endorsement: str | None) -> dict:
        try:
            key = EcPublicJwk.model_validate(jwk)
        except ValidationError as exc:
            raise ControlError(400, "invalid_jwk") from exc
        now = self.clock()
        new_kid = jwk_thumbprint(key)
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
        with self.db.transaction():
            kid = self.store.upsert_agent(name[:64], key, self.clock())
            self._audit("agent", "agent_key_registered", ref=f"agent:{name[:64]} kid:{kid}")
        self._emit("agent_registered", name=name[:64], kid=kid)
        return {"kid": kid}

    # ================================================================ mandates

    async def register_mandate(self, token: str) -> dict:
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
        try:
            with self.db.transaction():
                self.store.insert_mandate(mandate.mandate_id, mandate.user_id, agent_kid, token,
                                          mandate.model_dump(mode="json"), now)
                self._audit("user", "mandate_registered", mandate_id=mandate.mandate_id,
                            reason_text=mandate.task[:200],
                            ref=f"budget:{mandate.budget_total} auto_limit:{mandate.auto_limit_per_purchase}")
        except Exception as exc:
            if "UNIQUE" in str(exc):
                raise ControlError(409, "mandate_exists") from exc
            raise
        self._emit("mandate_registered", mandate=self.mandate_view(mandate.mandate_id))
        asyncio.get_running_loop().create_task(self._dispatch_to_agent(mandate.mandate_id))
        return self.mandate_view(mandate.mandate_id)

    async def _dispatch_to_agent(self, mandate_id: str) -> None:
        try:
            async with httpx.AsyncClient(timeout=5, transport=self.agent_transport) as c:
                r = await c.post(f"{self.settings.agent_url}/runs", json={"mandate_id": mandate_id},
                                 headers={"Authorization": f"Bearer {self.settings.agent_link_token}"})
            ok = r.status_code in (200, 202)
        except httpx.HTTPError:
            ok = False
        self._emit("agent_dispatch", mandate_id=mandate_id, ok=ok)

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
            "created_at": record.created_at,
            "revoked_at": record.revoked_at,
        }

    # ================================================================ agent tools: shopping

    async def search(self, mandate_id: str, query: str, category: str | None, merchant: str | None,
                     limit: int = 10) -> list[dict]:
        self._active_mandate(mandate_id)
        merchants = [merchant] if merchant else list(self.shops.merchants)
        if merchant and merchant not in self.shops.merchants:
            raise ControlError(404, "unknown_merchant")
        limit = max(1, min(limit, 20))

        async def one(m: str) -> tuple[str, Any]:
            try:
                return m, await self.shops.search(m, query[:100], category, limit)
            except ShopError:
                return m, None

        clean: list[AgentProduct] = []
        for m, raw in await asyncio.gather(*(one(m) for m in merchants)):
            if raw is None:
                self._emit("shop_unavailable", merchant=m)
                continue
            scan = firewall.filter_products(m, raw)
            for q in scan.quarantined:
                self._quarantine(q, "search")
            clean.extend(scan.clean)
        self._emit("agent_action", mandate_id=mandate_id, action="search", query=query[:100],
                   category=category, results=len(clean))
        return [p.model_dump() for p in clean]

    async def get_product(self, mandate_id: str, merchant: str, sku: str) -> dict:
        self._active_mandate(mandate_id)
        try:
            raw = await self.shops.get_product(merchant, sku)
        except ShopError as exc:
            raise ControlError(502, "shop_unavailable", str(exc)) from exc
        result = firewall.check_product(merchant, raw)
        if isinstance(result, Quarantined):
            self._quarantine(result, "product")
            raise ControlError(422, "product_quarantined")
        return result.model_dump()

    async def create_checkout(self, mandate_id: str, merchant: str, items: list[dict[str, Any]]) -> dict:
        self._active_mandate(mandate_id)
        if not items or len(items) > 20:
            raise ControlError(400, "invalid_items")
        clean_items = []
        for it in items:
            sku, qty = it.get("sku"), it.get("quantity", 1)
            if not isinstance(sku, str) or not isinstance(qty, int) or isinstance(qty, bool) or not 1 <= qty <= 100:
                raise ControlError(400, "invalid_items")
            clean_items.append({"sku": sku[:64], "quantity": qty})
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
                self._quarantine(checked, "checkout")
                raise ControlError(422, "checkout_rejected", f"{it['sku']} is quarantined")
        try:
            raw = await self.shops.create_checkout(merchant, clean_items)
            checkout = firewall.check_checkout(merchant, raw)
        except ShopError as exc:
            raise ControlError(502, "shop_unavailable", str(exc)) from exc
        except CheckoutRejected as rej:
            self._quarantine(rej.quarantined, "checkout")
            raise ControlError(422, "checkout_rejected") from rej
        self._emit("agent_action", mandate_id=mandate_id, action="checkout", merchant=merchant,
                   checkout_id=checkout.checkout_id, total=checkout.total, lines=len(checkout.lines))
        return checkout.model_dump(mode="json")

    async def agent_message(self, mandate_id: str, text: str, final: bool) -> None:
        self._active_mandate_or_any(mandate_id)
        self._emit("agent_message", mandate_id=mandate_id, text=text[:2000], final=final)

    def _active_mandate_or_any(self, mandate_id: str) -> None:
        if self.store.mandate(mandate_id) is None:
            raise ControlError(404, "unknown_mandate")

    # ================================================================ payments

    async def _fresh_checkout(self, merchant: str, checkout_id: str) -> Checkout:
        try:
            raw = await self.shops.get_checkout(merchant, checkout_id)
            checkout = firewall.check_checkout(merchant, raw)
        except ShopError as exc:
            raise ControlError(502, "checkout_unavailable", str(exc)) from exc
        except CheckoutRejected as rej:
            self._quarantine(rej.quarantined, "checkout")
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

        checkout = await self._fresh_checkout(merchant, checkout_id)
        now = self.clock()
        new_payment: str | None = None
        replayed = False
        with self.db.transaction():
            spent = self.store.spent(mandate_id)
            result = evaluate(record.token, closed_token, checkout, spent,
                              trusted_user_keys=self.store.trusted_user_keys(), now=now,
                              revoked=record.status == "revoked")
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
                   total=checkout.total, merchant=checkout.merchant)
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
            self._audit("gateway", "payment_charge_response", decision=charged.status,
                        mandate_id=row["mandate_id"], ref=f"order:{order_id}", reason_text=charged.detail[:200])
        await self._confirm(row, req, adapter, first_result=charged.status)

    async def _confirm(self, row: Any, req: ChargeRequest, adapter: PaymentAdapter, first_result: str) -> None:
        confirmed = await adapter.status(req.order_id)
        if confirms(confirmed, req):
            final = "approved"
        elif confirmed.status == "declined":
            final = "declined"
        else:
            final = "unknown"
        now = self.clock()
        text = {"approved": reasons.PAYMENT_APPROVED, "declined": reasons.PAYMENT_DECLINED}.get(final, reasons.PAYMENT_UNKNOWN)
        with self.db.transaction():
            current = self.store.payment(req.order_id)
            if current is None or current["status"] in ("approved", "declined"):
                return  # already settled by another path
            self.store.update_payment(req.order_id, final, now, confirmed.provider_ref, confirmed.detail[:200])
            self._audit("control", "payment_status", decision=final, mandate_id=row["mandate_id"],
                        reason_text=text, ref=f"order:{req.order_id} amount:{req.amount} provider:{adapter.name}")
        self._emit("payment", mandate_id=row["mandate_id"], order_id=req.order_id, cart_hash=row["cart_hash"],
                   status=final, amount=req.amount, text=text, mandate=self.mandate_view(row["mandate_id"]))

    async def reconcile(self, min_age: int = 3) -> int:
        """Re-check payments whose outcome is not final. Returns how many were checked."""
        now = self.clock()
        n = 0
        for row in self.store.unsettled_payments():
            # A "charging" row is normally being charged right now; give that call time to finish.
            age_needed = 30 if row["status"] == "charging" else min_age
            if now - row["updated_at"] < age_needed:
                continue
            n += 1
            adapter = self._adapter(row["provider"])
            await self._confirm(row, self._charge_request(row), adapter, first_result=row["status"])
        return n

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
            fresh = await self._fresh_checkout(dec["merchant"], dec["checkout_id"])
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
                "amount_text": format_gel(pay["amount"]),
            },
        }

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
