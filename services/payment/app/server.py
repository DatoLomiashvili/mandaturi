"""Mock payment gateway. Test tokens only; it never sees card data.

    tok_ok        -> approved
    tok_declined  -> declined
    tok_timeout   -> the charge is accepted and becomes "approved" after a delay,
                     but the HTTP reply is held longer than the client's timeout.
                     This reproduces the dangerous real-world case "timed out, but
                     the money moved", which is why control confirms with a status query.

Idempotent by order_id: repeating a charge returns the existing charge (no double
charge); the same order_id with a different amount is refused (409).
Every response body is signed: X-Mock-Signature = HMAC-SHA256(secret, body).
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import time
from typing import Annotated, Literal

from fastapi import FastAPI
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

SIG_HEADER = "X-Mock-Signature"
TOKENS = {"tok_ok", "tok_declined", "tok_timeout"}


class ChargeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    amount: Annotated[int, Field(strict=True, ge=1)]
    currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
    description: Annotated[str, StringConstraints(max_length=200)] = ""
    payment_method: Literal["card", "credit"] = "card"
    token: str


def build_app(secret: str | None = None, timeout_delay: float | None = None, settle_delay: float | None = None) -> FastAPI:
    secret = secret or os.environ.get("MOCK_GATEWAY_SECRET", "dev-mock-gateway-secret")
    hold = timeout_delay if timeout_delay is not None else float(os.environ.get("MOCK_TIMEOUT_DELAY", "15"))
    settle = settle_delay if settle_delay is not None else float(os.environ.get("MOCK_SETTLE_DELAY", "4"))
    app = FastAPI(title="Mock payment gateway (test tokens only)")
    charges: dict[str, dict] = {}

    def signed(status: int, data: dict) -> Response:
        body = json.dumps(data, ensure_ascii=False).encode()
        sig = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        return Response(body, status_code=status, media_type="application/json", headers={SIG_HEADER: sig})

    def current(charge: dict) -> dict:
        if charge["status"] == "processing" and time.monotonic() >= charge["_settles_at"]:
            charge["status"] = "approved"
        return {k: v for k, v in charge.items() if not k.startswith("_")}

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok"}

    @app.post("/v1/charges")
    async def charge(body: ChargeIn) -> Response:
        if body.token not in TOKENS:
            return signed(400, {"error": "unknown_test_token", "status": "declined", "order_id": body.order_id})
        existing = charges.get(body.order_id)
        if existing is not None:
            if existing["amount"] != body.amount or existing["currency"] != body.currency:
                return signed(409, {"error": "order_id_reused_with_different_amount", "order_id": body.order_id})
            return signed(200, current(existing))
        status = {"tok_ok": "approved", "tok_declined": "declined", "tok_timeout": "processing"}[body.token]
        record = {
            "charge_id": f"ch_{len(charges) + 1:06d}", "order_id": body.order_id, "amount": body.amount,
            "currency": body.currency, "status": status, "payment_method": body.payment_method,
            "detail": {"approved": "approved", "declined": "insufficient funds (test)",
                       "processing": "processing"}[status],
            "_settles_at": time.monotonic() + settle,
        }
        charges[body.order_id] = record
        if body.token == "tok_timeout":
            await asyncio.sleep(hold)  # hold the reply past the client's timeout
        return signed(200, current(record))

    @app.get("/v1/charges/{order_id}")
    def get_charge(order_id: str) -> Response:
        if order_id not in charges:
            return signed(404, {"error": "not_found", "order_id": order_id})
        return signed(200, current(charges[order_id]))

    app.state.charges = charges
    return app


app = build_app()
