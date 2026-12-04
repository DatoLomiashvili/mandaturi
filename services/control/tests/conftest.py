"""Shared test world: one user, one agent, two mock shops, a fixed clock."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric import ec

from app.mandates import (
    TrustedUserKey,
    generate_private_key,
    public_jwk,
    sign_closed_mandate,
    sign_open_mandate,
    trusted_key_entry,
)
from app.models import Checkout, ClosedMandate, Cnf, OpenMandate, cart_hash

NOW = 1_780_000_000  # fixed "now" (Unix seconds); tests never read the real clock
HOUR = 3600


@dataclass
class World:
    user_key: ec.EllipticCurvePrivateKey = field(default_factory=generate_private_key)
    agent_key: ec.EllipticCurvePrivateKey = field(default_factory=generate_private_key)
    now: int = NOW

    @property
    def trusted(self) -> dict[str, TrustedUserKey]:
        kid, entry = trusted_key_entry("user-1", self.user_key.public_key())
        return {kid: entry}

    # ----- builders -----

    def open_mandate(self, **overrides: Any) -> OpenMandate:
        data: dict[str, Any] = {
            "mandate_id": "m-001",
            "user_id": "user-1",
            "cnf": Cnf(jwk=public_jwk(self.agent_key)).model_dump(),
            "task": "იყიდე სასკოლო წიგნები და რვეულები",
            "currency": "GEL",
            "budget_total": 20_000,  # 200,00 ₾
            "auto_limit_per_purchase": 5_000,  # 50,00 ₾
            "allowed_categories": ["books", "stationery"],
            "allowed_merchants": ["tsignebi", "teqnika"],
            "allowed_payment_methods": ["card", "credit"],
            "credit_requires_human": True,
            "nbf": self.now - HOUR,
            "exp": self.now + 24 * HOUR,
        }
        data.update(overrides)
        return OpenMandate.model_validate(data)

    def checkout(self, **overrides: Any) -> Checkout:
        lines = overrides.pop(
            "lines",
            [
                {"sku": "bk-101", "title": "ვეფხისტყაოსანი", "category": "books", "quantity": 1, "unit_price": 1_800},
                {"sku": "st-7", "title": "რვეული 48 ფურცელი", "category": "stationery", "quantity": 2, "unit_price": 350},
            ],
        )
        data: dict[str, Any] = {
            "checkout_id": "co-001",
            "merchant": "tsignebi",
            "currency": "GEL",
            "lines": lines,
        }
        data.update(overrides)
        data.setdefault("total", sum(l["quantity"] * l["unit_price"] for l in data["lines"]))
        return Checkout.model_validate(data)

    def closed_for(self, checkout: Checkout, mandate: OpenMandate | None = None, **overrides: Any) -> ClosedMandate:
        mandate = mandate or self.open_mandate()
        data: dict[str, Any] = {
            "mandate_id": mandate.mandate_id,
            "merchant": checkout.merchant,
            "checkout_id": checkout.checkout_id,
            "cart_hash": cart_hash(checkout),
            "total": checkout.total,
            "payment_method": "card",
            "iat": self.now,
        }
        data.update(overrides)
        return ClosedMandate.model_validate(data)

    # ----- signing -----

    def sign_open(self, mandate: OpenMandate | None = None, key: ec.EllipticCurvePrivateKey | None = None) -> str:
        return sign_open_mandate(mandate or self.open_mandate(), key or self.user_key)

    def sign_closed(self, closed: ClosedMandate, key: ec.EllipticCurvePrivateKey | None = None) -> str:
        return sign_closed_mandate(closed, key or self.agent_key)

    def tokens(
        self,
        checkout: Checkout | None = None,
        mandate: OpenMandate | None = None,
        **closed_overrides: Any,
    ) -> tuple[str, str, Checkout]:
        """Valid open + closed tokens for a checkout (the happy path)."""
        mandate = mandate or self.open_mandate()
        checkout = checkout or self.checkout()
        closed = self.closed_for(checkout, mandate, **closed_overrides)
        return self.sign_open(mandate), self.sign_closed(closed), checkout


@pytest.fixture
def world() -> World:
    return World()
