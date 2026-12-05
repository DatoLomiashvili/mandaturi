"""The policy engine: one pure function that returns allow / ask / block.

Pure means: no I/O, no clock, no randomness, no globals. Everything it needs is
an argument, including `now`. The same inputs always give the same decision, so
every decision can be replayed and explained from the audit log.

Order of checks (first failing check wins):
  1  both signatures valid, closed mandate signed by the cnf key     -> block bad_signature
  2  nbf <= now < exp                                                -> block mandate_expired
  2a mandate not revoked by the user (addition, DECISIONS D21)       -> block mandate_revoked
  3  merchant allowed                                                -> block merchant_not_allowed
  4  every line's category allowed (unless any_category)             -> block category_not_allowed
  4b if the user signed for exact items: every line is one of them,
     same variant, no more of it, no dearer (DECISIONS D44)          -> block item_not_in_mandate
  4c the cart goes to exactly the address the user signed (D52)      -> block delivery_not_in_mandate
  4a payment method allowed (addition, DECISIONS D9)                 -> block payment_method_not_allowed
  5  checkout currency equals mandate currency                       -> block currency_mismatch
  6  closed mandate describes exactly the checkout control fetched   -> block cart_changed
  7  spent + total <= budget_total                                   -> block budget_exceeded
  8  credit and credit_requires_human                                -> ask credit_requires_human
  9  total (+ what the agent just paid unasked at this shop) > auto_limit_per_purchase
                                                                     -> ask over_auto_limit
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
    recent_auto: int = 0,
) -> PolicyResult:
    """`recent_auto`: what the agent already paid at this shop without asking, in the last
    few minutes (DECISIONS D38). It counts towards the auto limit, so one cart cut into
    several small ones still reaches the user."""
    if spent < 0 or recent_auto < 0:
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

    # 4. Every line's category (skipped only if the user signed "any category").
    for line in checkout.lines:
        if not om.any_category and line.category not in om.allowed_categories:
            return done(_block(ReasonCode.CATEGORY_NOT_ALLOWED, reasons.category_not_allowed(line.category)))

    # 4b. The user chose exact items: the cart may hold only those, as chosen, at no higher price.
    if om.items:
        chosen = {item.sku: item for item in om.items if item.merchant == checkout.merchant}
        for line in checkout.lines:
            item = chosen.get(line.sku)
            if item is None:
                text = reasons.item_not_chosen(line.title)
            elif dict(line.options) != dict(item.options):
                text = reasons.item_other_variant(line.title, dict(item.options), dict(line.options))
            elif line.quantity > item.quantity:
                text = reasons.item_too_many(line.title, item.quantity, line.quantity)
            elif line.unit_price > item.max_unit_price:
                text = reasons.item_price_above(line.title, line.unit_price, item.max_unit_price)
            else:
                continue
            return done(_block(ReasonCode.ITEM_NOT_IN_MANDATE, text))

    # 4c. The shop sends it where the user said, and nowhere else.
    if checkout.delivery != om.delivery:
        return done(_block(ReasonCode.DELIVERY_NOT_IN_MANDATE, reasons.delivery_not_in_mandate()))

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

    # 9. Above the per-purchase auto limit, alone or together with what was just paid unasked.
    if checkout.total > om.auto_limit_per_purchase:
        return done(
            Decision(
                "ask",
                ReasonCode.OVER_AUTO_LIMIT,
                reasons.over_auto_limit(checkout.total, om.auto_limit_per_purchase),
            )
        )
    if checkout.total + recent_auto > om.auto_limit_per_purchase:
        return done(
            Decision(
                "ask",
                ReasonCode.OVER_AUTO_LIMIT,
                reasons.over_auto_limit_together(checkout.total, recent_auto, om.auto_limit_per_purchase),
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
    recent_auto: int = 0,
) -> Decision:
    """decide(open_mandate, closed_mandate, checkout, spent) -> (decision, reason_code, reason_text_ka)."""
    return evaluate(
        open_mandate, closed_mandate, checkout, spent,
        trusted_user_keys=trusted_user_keys, now=now, revoked=revoked, recent_auto=recent_auto,
    ).decision
