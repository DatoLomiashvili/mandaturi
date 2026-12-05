"""Pydantic models for mandates and checkouts.

All models forbid extra fields and are frozen. Money fields are strict ints
(tetri): a float, a numeric string or a bool is rejected, not coerced.
Collections are tuples so a validated object cannot be mutated afterwards.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .canonical import canonical_json, sha256_hex

# ---------- shared field types ----------

Tetri = Annotated[int, Field(strict=True, ge=0)]
PositiveTetri = Annotated[int, Field(strict=True, gt=0)]
UnixTime = Annotated[int, Field(strict=True, ge=0)]
Identifier = Annotated[
    str, StringConstraints(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$")
]
Slug = Annotated[str, StringConstraints(min_length=1, max_length=64, pattern=r"^[a-z0-9][a-z0-9_-]*$")]
CurrencyCode = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
CartHash = Annotated[str, StringConstraints(pattern=r"^sha256:[0-9a-f]{64}$")]
B64Url = Annotated[str, StringConstraints(min_length=43, max_length=43, pattern=r"^[A-Za-z0-9_-]+$")]

PaymentMethod = Literal["card", "credit"]  # credit = installment (განვადება)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# ---------- key binding ----------


class EcPublicJwk(_Strict):
    """A P-256 public key as a JWK. extra="forbid" means a private key ('d') is rejected."""

    kty: Literal["EC"]
    crv: Literal["P-256"]
    x: B64Url
    y: B64Url


class Cnf(_Strict):
    """Confirmation claim (RFC 7800): the key that is allowed to act on this mandate."""

    jwk: EcPublicJwk


# ---------- delivery ----------


class Delivery(_Strict):
    """Where the order goes, as the user signed it (DECISIONS D52). A copy, not a reference to the
    address book: editing or deleting an address later does not change a signed mandate.
    Any country: many buyers ship to a transport company's warehouse abroad (a US or Chinese
    address with their customer code in line2), which brings the parcel on to Georgia."""

    label: Annotated[str, StringConstraints(min_length=1, max_length=40)]
    recipient: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    phone: Annotated[str, StringConstraints(pattern=r"^\+?[0-9][0-9 ()-]{5,24}$")]
    country: Annotated[str, StringConstraints(pattern=r"^[A-Z]{2}$")]  # ISO 3166-1 alpha-2
    region: Annotated[str, StringConstraints(max_length=60)] = ""  # state, province, მხარე
    city: Annotated[str, StringConstraints(min_length=1, max_length=60)]
    line1: Annotated[str, StringConstraints(min_length=1, max_length=120)]
    line2: Annotated[str, StringConstraints(max_length=120)] = ""  # flat, suite, customer code
    postal_code: Annotated[str, StringConstraints(max_length=20)] = ""
    note: Annotated[str, StringConstraints(max_length=200)] = ""  # for the courier


def delivery_digest(delivery: Delivery) -> str:
    return "sha256:" + sha256_hex(canonical_json(delivery.model_dump(mode="json")))


# ---------- mandates ----------


class MandateItem(_Strict):
    """One exact thing the user chose from the shortlist and signed for."""

    merchant: Slug
    sku: Identifier
    title: Annotated[str, StringConstraints(min_length=1, max_length=200)]  # for people; not compared
    options: Options = Field(default_factory=dict)
    quantity: Annotated[int, Field(strict=True, ge=1, le=100)] = 1
    max_unit_price: PositiveTetri


class OpenMandate(_Strict):
    """Signed once by the user. Defines what the agent may do on its own."""

    mandate_id: Identifier
    user_id: Identifier
    cnf: Cnf
    task: Annotated[str, StringConstraints(min_length=1, max_length=500)]
    currency: Literal["GEL"]
    budget_total: PositiveTetri
    auto_limit_per_purchase: Tetri
    allowed_categories: Annotated[tuple[Slug, ...], Field(max_length=50)]
    # The user's explicit choice to not limit categories. Then allowed_categories must be empty,
    # and the shop list, budget and auto-limit are the limits.
    any_category: bool = False
    allowed_merchants: Annotated[tuple[Slug, ...], Field(min_length=1, max_length=50)]
    allowed_payment_methods: Annotated[tuple[PaymentMethod, ...], Field(min_length=1, max_length=5)]
    credit_requires_human: bool
    # The exact things to buy, when the user picked them from a shortlist (DECISIONS D44).
    # Empty = a broad mandate: anything within the categories, shops and budget.
    items: Annotated[tuple[MandateItem, ...], Field(max_length=20)] = ()
    # With items: do not buy now; buy when a shop's price is at or under each item's max_unit_price.
    wait_for_price: bool = False
    # Where the shop delivers. The user picks it from their address book when signing;
    # control passes it to the shop and the policy checks the shop's cart carries exactly it.
    delivery: Delivery | None = None
    nbf: UnixTime
    exp: UnixTime

    @model_validator(mode="after")
    def _consistent(self) -> OpenMandate:
        if self.wait_for_price and not self.items:
            raise ValueError("wait_for_price needs items")
        for item in self.items:
            if item.merchant not in self.allowed_merchants:
                raise ValueError("an item's merchant must be an allowed merchant")
        if self.nbf >= self.exp:
            raise ValueError("nbf must be earlier than exp")
        if self.auto_limit_per_purchase > self.budget_total:
            raise ValueError("auto_limit_per_purchase cannot exceed budget_total")
        if self.any_category == bool(self.allowed_categories):
            raise ValueError("give allowed_categories, or any_category=true with none listed")
        return self


class ClosedMandate(_Strict):
    """Signed by the agent's key (the one in cnf), once per purchase."""

    mandate_id: Identifier
    merchant: Slug
    checkout_id: Identifier
    cart_hash: CartHash
    total: Tetri
    payment_method: PaymentMethod
    iat: UnixTime


# ---------- checkout (as control fetched it from the shop) ----------


OptionText = Annotated[str, StringConstraints(min_length=1, max_length=30)]
Options = Annotated[dict[OptionText, OptionText], Field(max_length=5)]


class CheckoutLine(_Strict):
    sku: Identifier
    title: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    category: Slug
    quantity: Annotated[int, Field(strict=True, ge=1, le=1000)]
    unit_price: Tetri
    # the variant chosen, where the product comes in several: {"ზომა": "42"}
    options: Options = Field(default_factory=dict)


class Checkout(_Strict):
    checkout_id: Identifier
    merchant: Slug
    currency: CurrencyCode
    lines: Annotated[tuple[CheckoutLine, ...], Field(min_length=1, max_length=100)]
    total: Tetri
    delivery: Delivery | None = None  # where the shop will send it; control gave it from the mandate

    @model_validator(mode="after")
    def _total_matches_lines(self) -> Checkout:
        expected = sum(line.quantity * line.unit_price for line in self.lines)
        if self.total != expected:
            raise ValueError(f"total {self.total} does not equal sum of lines {expected}")
        return self


def checkout_for_agent(checkout: Checkout) -> dict:
    """The checkout as the agent sees and signs it. The delivery address appears only as its
    digest: the agent commits to it without learning where the user lives (DECISIONS D52).
    Without a delivery the field is left out, so such carts hash as they always did."""
    data = checkout.model_dump(mode="json")
    if checkout.delivery is None:
        data.pop("delivery")
    else:
        data["delivery"] = delivery_digest(checkout.delivery)
    return data


def cart_hash(checkout: Checkout) -> str:
    """Hash of the whole checkout (id, merchant, currency, lines, total, delivery digest)."""
    return "sha256:" + sha256_hex(canonical_json(checkout_for_agent(checkout)))


# ---------- statements signed by the user (besides the open mandate) ----------


class ApprovalStatement(_Strict):
    """The user's signed answer to one "ask". Bound to the exact cart by cart_hash."""

    approval_id: Identifier
    cart_hash: CartHash
    decision: Literal["approve", "deny"]
    iat: UnixTime


class RefundStatement(_Strict):
    """The user asks for money back on one payment. `amount` in tetri; omitted = everything left."""

    order_id: Identifier
    amount: PositiveTetri | None = None
    reason: Annotated[str, StringConstraints(max_length=300)] = ""
    iat: UnixTime


class RevokeStatement(_Strict):
    mandate_id: Identifier
    iat: UnixTime


class KeyEndorsement(_Strict):
    """An existing user key vouches for a new key of the same user."""

    user_id: Identifier
    new_kid: Annotated[str, StringConstraints(min_length=43, max_length=43, pattern=r"^[A-Za-z0-9_-]+$")]
    iat: UnixTime
