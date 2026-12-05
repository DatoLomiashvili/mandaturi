"""A full Control wired to fakes, plus a user and an agent that sign things."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import httpx

from app.config import Settings
from app.main import build_control
from app.mandates import (
    APPROVAL_TYP,
    REFUND_TYP,
    REVOKE_TYP,
    generate_private_key,
    public_jwk,
    sign_closed_mandate,
    sign_open_mandate,
    sign_user_statement,
)
from app.models import Checkout, ClosedMandate, Cnf, OpenMandate, cart_hash
from app.service import Control

from .fakes import GATEWAY_SECRET, FakeGateway, FakeShops

T0 = 1_780_000_000


class Clock:
    def __init__(self, now: int = T0) -> None:
        self.now = now

    def __call__(self) -> int:
        return self.now


@dataclass
class Harness:
    clock: Clock = field(default_factory=Clock)
    shops: FakeShops = field(default_factory=FakeShops)
    gateway: FakeGateway = field(default_factory=FakeGateway)
    user_key: Any = field(default_factory=generate_private_key)
    agent_key: Any = field(default_factory=generate_private_key)
    dispatched: list[str] = field(default_factory=list)
    control: Control = field(init=False)

    def __post_init__(self) -> None:
        settings = Settings(db_path=":memory:", mock_gateway_url="http://gateway", mock_gateway_secret=GATEWAY_SECRET,
                            agent_url="http://agent", agent_link_token="link")

        def agent_handler(request: httpx.Request) -> httpx.Response:
            self.dispatched.append(request.content.decode())
            return httpx.Response(202, json={"ok": True})

        self.control = build_control(settings, shops=self.shops, clock=self.clock,
                                     payment_transport=self.gateway.transport(),
                                     agent_transport=httpx.MockTransport(agent_handler))
        # most tests search the test shops: switch the test catalogs on (as the demo switch does)
        with self.control.db.transaction():
            self.control.store.set_setting("test_catalogs", True)

    # ---------------------------------------------------------------- setup

    async def setup(self, **mandate_overrides: Any) -> OpenMandate:
        await self.control.register_user_key("demo-user", public_jwk(self.user_key).model_dump(), None)
        await self.control.register_agent("mandaturi-agent", public_jwk(self.agent_key).model_dump())
        return await self.new_mandate(**mandate_overrides)

    def open_mandate(self, **overrides: Any) -> OpenMandate:
        data: dict[str, Any] = {
            "mandate_id": "m-001",
            "user_id": "demo-user",
            "cnf": Cnf(jwk=public_jwk(self.agent_key)).model_dump(),
            "task": "იყიდე წიგნები",
            "currency": "GEL",
            "budget_total": 20_000,
            "auto_limit_per_purchase": 5_000,
            "allowed_categories": ["books", "stationery"],
            "allowed_merchants": ["tsignebi", "teqnika"],
            "allowed_payment_methods": ["card", "credit"],
            "credit_requires_human": True,
            "nbf": self.clock.now - 60,
            "exp": self.clock.now + 3600,
        }
        data.update(overrides)
        return OpenMandate.model_validate(data)

    async def new_mandate(self, **overrides: Any) -> OpenMandate:
        m = self.open_mandate(**overrides)
        await self.control.register_mandate(sign_open_mandate(m, self.user_key))
        return m

    # ---------------------------------------------------------------- agent side

    async def checkout(self, merchant: str = "tsignebi", items: list[dict] | None = None,
                       mandate_id: str = "m-001") -> Checkout:
        items = items or [{"sku": "bk-101", "quantity": 1}]
        raw = await self.control.create_checkout(mandate_id, merchant, items)
        return Checkout.model_validate(raw)

    def closed(self, co: Checkout, mandate_id: str = "m-001", key: Any = None, **overrides: Any) -> str:
        data = {"mandate_id": mandate_id, "merchant": co.merchant, "checkout_id": co.checkout_id,
                "cart_hash": cart_hash(co), "total": co.total, "payment_method": "card", "iat": self.clock.now}
        data.update(overrides)
        return sign_closed_mandate(ClosedMandate.model_validate(data), key or self.agent_key)

    async def buy(self, merchant: str = "tsignebi", items: list[dict] | None = None, **closed_overrides: Any) -> dict:
        co = await self.checkout(merchant, items)
        return await self.control.pay(self.closed(co, **closed_overrides))

    # ---------------------------------------------------------------- user side

    def approval_token(self, approval_id: str, cart: str, decision: str = "approve", key: Any = None,
                       iat: int | None = None) -> str:
        claims = {"approval_id": approval_id, "cart_hash": cart, "decision": decision,
                  "iat": self.clock.now if iat is None else iat}
        return sign_user_statement(claims, key or self.user_key, APPROVAL_TYP)

    def refund_token(self, order_id: str, amount: int | None = None, key: Any = None, iat: int | None = None) -> str:
        claims = {"order_id": order_id, "iat": self.clock.now if iat is None else iat}
        if amount is not None:
            claims["amount"] = amount
        return sign_user_statement(claims, key or self.user_key, REFUND_TYP)

    def revoke_token(self, mandate_id: str = "m-001", key: Any = None) -> str:
        return sign_user_statement({"mandate_id": mandate_id, "iat": self.clock.now}, key or self.user_key, REVOKE_TYP)
