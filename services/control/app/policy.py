"""The policy engine: one pure function that returns allow / ask / block.

Pure means: no I/O, no clock, no randomness, no globals. Everything it needs is
an argument, including `now`. The same inputs always give the same decision, so
every decision can be replayed and explained from the audit log.

Order of checks (first failing check wins):
  1  both signatures valid, closed mandate signed by the cnf key     -> block bad_signature
  2  nbf <= now < exp                                                -> block mandate_expired
  2a mandate not revoked by the user (addition, DECISIONS D21)       -> block mandate_revoked
  3  merchant allowed                                                -> block merchant_not_allowed
  4  every line's category allowed                                   -> block category_not_allowed
  4a payment method allowed (addition, DECISIONS D9)                 -> block payment_method_not_allowed
  5  checkout currency equals mandate currency                       -> block currency_mismatch
  6  closed mandate describes exactly the checkout control fetched   -> block cart_changed
  7  spent + total <= budget_total                                   -> block budget_exceeded
  8  credit and credit_requires_human                                -> ask credit_requires_human
  9  total > auto_limit_per_purchase                                 -> ask over_auto_limit
  10 otherwise                                                       -> allow within_mandate
All blocks come before all asks: a human is never asked to approve something
that would be blocked anyway.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, NamedTuple

from . import reasons
from .mandates import (
    MandateError,
    TrustedUserKey,
    verify_closed_mandate,
    verify_open_mandate,
)
from .models import Checkout, ClosedMandate, OpenMandate, cart_hash
from .reasons import ReasonCode

Verdict = Literal["allow", "ask", "block"]


class Decision(NamedTuple):
    decision: Verdict
    reason_code: ReasonCode
    reason_text_ka: str


@dataclass(frozen=True)
class PolicyResult:
    """The decision plus what was verified on the way (for the caller and the audit log)."""

    decision: Decision
    open_mandate: OpenMandate | None
    closed_mandate: ClosedMandate | None


def _block(code: ReasonCode, text: str) -> Decision:
    return Decision("block", code, text)


def evaluate(
    open_mandate: str,
    closed_mandate: str,
    checkout: Checkout,
    spent: int,
    *,
    trusted_user_keys: Mapping[str, TrustedUserKey],
    now: int,
    revoked: bool = False,
) -> PolicyResult:
    if spent < 0:
        raise ValueError("spent cannot be negative")

    # 1. Signatures and key binding.
    try:
        om = verify_open_mandate(open_mandate, trusted_user_keys)
    except MandateError:
        return PolicyResult(_block(ReasonCode.BAD_SIGNATURE, reasons.bad_signature()), None, None)
    try:
        cm = verify_closed_mandate(closed_mandate, om)
    except MandateError:
        return PolicyResult(_block(ReasonCode.BAD_SIGNATURE, reasons.bad_signature()), om, None)

    def done(d: Decision) -> PolicyResult:
        return PolicyResult(d, om, cm)

    # 2. Time window: nbf <= now < exp.
    if now < om.nbf:
        return done(_block(ReasonCode.MANDATE_EXPIRED, reasons.mandate_not_yet_valid()))
    if now >= om.exp:
        return done(_block(ReasonCode.MANDATE_EXPIRED, reasons.mandate_expired()))

    # 2a. Kill switch: the user revoked the mandate.
    if revoked:
        return done(_block(ReasonCode.MANDATE_REVOKED, reasons.mandate_revoked()))

    # 3. Merchant (the shop control actually fetched the checkout from).
    if checkout.merchant not in om.allowed_merchants:
        return done(_block(ReasonCode.MERCHANT_NOT_ALLOWED, reasons.merchant_not_allowed(checkout.merchant)))

    # 4. Every line's category.
    for line in checkout.lines:
        if line.category not in om.allowed_categories:
            return done(_block(ReasonCode.CATEGORY_NOT_ALLOWED, reasons.category_not_allowed(line.category)))

    # 4a. Payment method is one the user allowed.
    if cm.payment_method not in om.allowed_payment_methods:
        return done(
            _block(ReasonCode.PAYMENT_METHOD_NOT_ALLOWED, reasons.payment_method_not_allowed(cm.payment_method))
        )

    # 5. Currency.
    if checkout.currency != om.currency:
        return done(
            _block(ReasonCode.CURRENCY_MISMATCH, reasons.currency_mismatch(checkout.currency, om.currency))
        )

    # 6. What the agent signed is exactly what the shop says now.
    if (
        cm.cart_hash != cart_hash(checkout)
        or cm.merchant != checkout.merchant
        or cm.checkout_id != checkout.checkout_id
        or cm.total != checkout.total
    ):
        return done(_block(ReasonCode.CART_CHANGED, reasons.cart_changed()))

    # 7. Budget.
    if spent + checkout.total > om.budget_total:
        return done(
            _block(
                ReasonCode.BUDGET_EXCEEDED,
                reasons.budget_exceeded(spent, checkout.total, om.budget_total),
            )
        )

    # 8. Credit needs a human.
    if cm.payment_method == "credit" and om.credit_requires_human:
        return done(Decision("ask", ReasonCode.CREDIT_REQUIRES_HUMAN, reasons.credit_requires_human()))

    # 9. Above the per-purchase auto limit.
    if checkout.total > om.auto_limit_per_purchase:
        return done(
            Decision(
                "ask",
                ReasonCode.OVER_AUTO_LIMIT,
                reasons.over_auto_limit(checkout.total, om.auto_limit_per_purchase),
            )
        )

    # 10.
    return done(Decision("allow", ReasonCode.WITHIN_MANDATE, reasons.within_mandate()))


def decide(
    open_mandate: str,
    closed_mandate: str,
    checkout: Checkout,
    spent: int,
    *,
    trusted_user_keys: Mapping[str, TrustedUserKey],
    now: int,
    revoked: bool = False,
) -> Decision:
    """decide(open_mandate, closed_mandate, checkout, spent) -> (decision, reason_code, reason_text_ka)."""
    return evaluate(
        open_mandate, closed_mandate, checkout, spent,
        trusted_user_keys=trusted_user_keys, now=now, revoked=revoked,
    ).decision
