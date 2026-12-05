"""Mock bank, shaped like TBC's E-Commerce API. Test tokens only; it never sees card data.

The paths, fields and the callback behaviour follow TBC's public documentation, so moving
to TBC's sandbox means replacing one adapter class in control:

    POST /v1/tpay/access-token              client_id + client_secret (form), apikey header
    POST /v1/tpay/payments                  create; answers "Created" with a payId
    (callback)                              the bank POSTs {"PaymentId": "..."} to callbackUrl
    GET  /v1/tpay/payments/{payId}          the only source of truth for a payment's status
    POST /v1/tpay/payments/{payId}/cancel   refund, full or (once) partial

Statuses are TBC's: Created, Succeeded, Failed, Expired, WaitingConfirm.
The callback carries nothing but the id on purpose: whoever receives it must ask the bank
(GET) what really happened, so a forged callback cannot mark anything as paid.

OUR ADDITIONS, not part of TBC's API (listed in the README as mock):
- `test_token` on create stands in for the saved card and makes outcomes repeatable:
    tok_ok        Succeeded after a moment, then the callback
    tok_declined  Failed (insufficient funds) after a moment, then the callback
    tok_timeout   the money moves, but the reply is held past the client's timeout and no
                  callback is sent: "timed out, but paid", found only by asking again
    tok_expired   nothing happens: no callback, the payment expires unpaid
- `Idempotency-Key` on create and cancel: a retried request never charges or refunds twice.
- GET /v1/tpay/payments?merchantPaymentId=...  finds a payment whose create reply was lost.
- Statuses Refunded and PartiallyRefunded, and `returnedAmount` in the status answer.

Amounts are decimal GEL (48.50), as in TBC's API. Control converts from tetri in its adapter.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import secrets
import time
from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import Annotated, Any
from urllib.parse import parse_qs

import httpx
from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

TOKENS = {"tok_ok", "tok_declined", "tok_timeout", "tok_expired"}
CLIENT_ID = "mandaturi-test"

Money = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Amount(_Strict):
    currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
    total: Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=2)]
    subtotal: Money = Decimal(0)
    tax: Money = Decimal(0)
    shipping: Money = Decimal(0)


class CreateIn(_Strict):
    amount: Amount
    returnurl: Annotated[str, StringConstraints(max_length=500)]
    callbackUrl: Annotated[str, StringConstraints(max_length=500)] | None = None
    merchantPaymentId: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    description: Annotated[str, StringConstraints(max_length=200)] = ""
    language: str = "KA"
    preAuth: bool = False
    test_token: str  # our addition; anything that is not a known test token is refused


class CancelIn(_Strict):
    amount: Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=2)] | None = None


async def _post_callback(url: str, pay_id: str) -> None:
    with contextlib.suppress(Exception):  # like a real bank: it tries, and does not care who listens
        async with httpx.AsyncClient(timeout=3) as c:
            await c.post(url, json={"PaymentId": pay_id})


def _problem(status: int, detail: str) -> JSONResponse:
    return JSONResponse({"type": "error", "title": detail, "status": status, "detail": detail}, status_code=status)


def build_app(secret: str | None = None, apikey: str | None = None, *, callback_delay: float | None = None,
              timeout_delay: float | None = None, settle_delay: float | None = None, expire_delay: float | None = None,
              send_callback: Callable[[str, str], Awaitable[None]] = _post_callback) -> FastAPI:
    env = os.environ.get
    secret = secret or env("MOCK_GATEWAY_SECRET", "dev-mock-gateway-secret")
    apikey = apikey or env("MOCK_GATEWAY_APIKEY", "dev-mock-apikey")
    delay = callback_delay if callback_delay is not None else float(env("MOCK_CALLBACK_DELAY", "1.5"))
    hold = timeout_delay if timeout_delay is not None else float(env("MOCK_TIMEOUT_DELAY", "15"))
    settle = settle_delay if settle_delay is not None else float(env("MOCK_SETTLE_DELAY", "9"))
    expire = expire_delay if expire_delay is not None else float(env("MOCK_EXPIRE_DELAY", "12"))

    app = FastAPI(title="Mock bank (TBC E-Commerce shape, test tokens only)")
    payments: dict[str, dict[str, Any]] = {}
    by_merchant_id: dict[str, str] = {}
    cancels: dict[str, dict[str, Any]] = {}  # Idempotency-Key -> the answer already given
    access_tokens: set[str] = set()
    tasks: set[asyncio.Task] = set()

    def authorised(authorization: str | None, key: str | None) -> bool:
        token = (authorization or "").removeprefix("Bearer ").strip()
        return key == apikey and token in access_tokens

    def settle_by_time(p: dict[str, Any]) -> None:
        """tok_timeout and tok_expired change state on their own, with no callback."""
        if p["status"] != "Created":
            return
        age = time.monotonic() - p["_created"]
        if p["_token"] == "tok_timeout" and age >= settle:
            p["status"] = "Succeeded"
        elif p["_token"] == "tok_expired" and age >= expire:
            p["status"], p["resultCode"] = "Expired", "expired"

    def view(p: dict[str, Any]) -> dict[str, Any]:
        settle_by_time(p)
        return {
            "payId": p["payId"], "status": p["status"], "currency": p["currency"], "amount": float(p["amount"]),
            "confirmedAmount": float(p["amount"]) if p["status"] in ("Succeeded", "Refunded", "PartiallyRefunded") else 0,
            "returnedAmount": float(p["returned"]), "merchantPaymentId": p["merchantPaymentId"],
            "resultCode": p.get("resultCode"), "preAuth": False, "httpStatusCode": 200,
        }

    async def finish_later(p: dict[str, Any]) -> None:
        await asyncio.sleep(delay)
        if p["_token"] == "tok_ok":
            p["status"], p["resultCode"] = "Succeeded", "approved"
        else:
            p["status"], p["resultCode"] = "Failed", "insufficient_funds"
        if p["_callback"]:
            await send_callback(p["_callback"], p["payId"])

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok"}

    @app.post("/v1/tpay/access-token")
    async def access_token(request: Request, key: Annotated[str | None, Header(alias="apikey")] = None) -> JSONResponse:
        # a urlencoded form, as TBC takes it; read by hand to need no extra package
        form = parse_qs((await request.body()).decode("utf-8", "replace"))
        client_id = (form.get("client_id") or [""])[0]
        client_secret = (form.get("client_secret") or [""])[0]
        if key != apikey or client_id != CLIENT_ID or not secrets.compare_digest(client_secret, secret):
            return _problem(401, "invalid client credentials")
        token = secrets.token_urlsafe(24)
        access_tokens.add(token)
        return JSONResponse({"access_token": token, "token_type": "Bearer", "expires_in": 86400})

    @app.post("/v1/tpay/payments")
    async def create(body: CreateIn, authorization: Annotated[str | None, Header()] = None,
                     key: Annotated[str | None, Header(alias="apikey")] = None) -> JSONResponse:
        if not authorised(authorization, key):
            return _problem(401, "unauthorized")
        if body.test_token not in TOKENS:
            return _problem(400, "unknown test token; this mock takes no card data")
        existing = payments.get(by_merchant_id.get(body.merchantPaymentId, ""))
        if existing is not None:  # a retry: the same payment, never a second charge
            if existing["amount"] != body.amount.total or existing["currency"] != body.amount.currency:
                return _problem(409, "merchantPaymentId reused with a different amount")
            p = existing
        else:
            pay_id = "pay-" + secrets.token_hex(8)
            p = {"payId": pay_id, "status": "Created", "amount": body.amount.total, "currency": body.amount.currency,
                 "returned": Decimal(0), "merchantPaymentId": body.merchantPaymentId, "resultCode": None,
                 "_token": body.test_token, "_callback": body.callbackUrl, "_created": time.monotonic(),
                 "_partial_used": False}
            payments[pay_id] = p
            by_merchant_id[body.merchantPaymentId] = pay_id
            if body.test_token in ("tok_ok", "tok_declined"):
                task = asyncio.create_task(finish_later(p))
                tasks.add(task)
                task.add_done_callback(tasks.discard)
            if body.test_token == "tok_timeout":
                await asyncio.sleep(hold)  # hold the reply past the client's timeout
        return JSONResponse({
            "payId": p["payId"], "status": "Created", "currency": p["currency"], "amount": float(p["amount"]),
            "links": [{"uri": f"/approve/{p['payId']}", "method": "REDIRECT", "rel": "approval_url"}],
            "transactionId": None, "preAuth": False, "recId": None, "httpStatusCode": 200,
        })

    @app.get("/v1/tpay/payments")
    def find(merchantPaymentId: str, authorization: Annotated[str | None, Header()] = None,
             key: Annotated[str | None, Header(alias="apikey")] = None) -> JSONResponse:
        if not authorised(authorization, key):
            return _problem(401, "unauthorized")
        p = payments.get(by_merchant_id.get(merchantPaymentId, ""))
        return _problem(404, "payment not found") if p is None else JSONResponse(view(p))

    @app.get("/v1/tpay/payments/{pay_id}")
    def status(pay_id: str, authorization: Annotated[str | None, Header()] = None,
               key: Annotated[str | None, Header(alias="apikey")] = None) -> JSONResponse:
        if not authorised(authorization, key):
            return _problem(401, "unauthorized")
        p = payments.get(pay_id)
        return _problem(404, "payment not found") if p is None else JSONResponse(view(p))

    @app.post("/v1/tpay/payments/{pay_id}/cancel")
    async def cancel(pay_id: str, request: Request, authorization: Annotated[str | None, Header()] = None,
                     key: Annotated[str | None, Header(alias="apikey")] = None,
                     idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None) -> JSONResponse:
        if not authorised(authorization, key):
            return _problem(401, "unauthorized")
        raw = await request.body()
        try:
            body = CancelIn.model_validate_json(raw or b"{}")
        except ValueError:
            return _problem(400, "invalid cancel request")
        if idempotency_key and idempotency_key in cancels:
            return JSONResponse(cancels[idempotency_key])
        p = payments.get(pay_id)
        if p is None:
            return _problem(404, "payment not found")
        settle_by_time(p)
        if p["status"] not in ("Succeeded", "PartiallyRefunded"):
            return _problem(400, f"a payment that is {p['status']} cannot be cancelled")
        left = p["amount"] - p["returned"]
        amount = body.amount if body.amount is not None else left
        if amount > left:
            return _problem(400, "amount is more than what is left to return")
        if amount < left:
            if p["_partial_used"]:
                return _problem(400, "a partial cancel is accepted only once")
            p["_partial_used"] = True
        p["returned"] += amount
        p["status"] = "Refunded" if p["returned"] == p["amount"] else "PartiallyRefunded"
        answer = {"payId": pay_id, "status": p["status"], "returnedAmount": float(p["returned"]),
                  "amount": float(amount), "httpStatusCode": 200}
        if idempotency_key:
            cancels[idempotency_key] = answer
        return JSONResponse(answer)

    app.state.payments = payments
    return app


app = build_app()
