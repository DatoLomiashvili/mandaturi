"""Adapter for our own mock gateway (services/payment).

The gateway signs every response body with HMAC-SHA256 (shared test secret), like a
real gateway signs callbacks; the adapter rejects unsigned or wrongly signed answers.
The test token (tok_ok / tok_declined / tok_timeout) comes from the wallet setting.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Callable

import httpx

from .base import ChargeRequest, PaymentResult

SIG_HEADER = "X-Mock-Signature"


def sign_body(secret: str, body: bytes) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


class MockGatewayAdapter:
    name = "mock"

    def __init__(self, base_url: str, secret: str, token: Callable[[], str], timeout: float = 5.0,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self.secret = secret
        self.token = token
        self.timeout = timeout
        self.transport = transport

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=self.base_url, timeout=self.timeout, transport=self.transport)

    def _verified(self, resp: httpx.Response) -> dict | None:
        sig = resp.headers.get(SIG_HEADER, "")
        if not hmac.compare_digest(sig, sign_body(self.secret, resp.content)):
            return None
        try:
            data = json.loads(resp.content)
        except ValueError:
            return None
        return data if isinstance(data, dict) else None

    @staticmethod
    def _result(data: dict) -> PaymentResult:
        status = data.get("status")
        mapped = {"approved": "approved", "declined": "declined", "processing": "pending"}.get(status, "unknown")
        amount = data.get("amount")
        return PaymentResult(
            status=mapped,  # type: ignore[arg-type]
            provider_ref=str(data.get("charge_id") or "") or None,
            detail=str(data.get("detail") or status or ""),
            amount=amount if isinstance(amount, int) and not isinstance(amount, bool) else None,
            currency=data.get("currency") if isinstance(data.get("currency"), str) else None,
        )

    async def charge(self, req: ChargeRequest) -> PaymentResult:
        body = {
            "order_id": req.order_id,
            "amount": req.amount,
            "currency": req.currency,
            "description": req.description,
            "payment_method": req.payment_method,
            "token": self.token(),
        }
        try:
            async with self._client() as client:
                resp = await client.post("/v1/charges", json=body)
        except httpx.TimeoutException:
            return PaymentResult("unknown", detail="timeout")
        except httpx.HTTPError as exc:
            return PaymentResult("unknown", detail=f"network error: {type(exc).__name__}")
        data = self._verified(resp)
        if data is None:
            return PaymentResult("unknown", detail="unsigned or badly signed gateway response")
        return self._result(data)

    async def status(self, order_id: str) -> PaymentResult:
        try:
            async with self._client() as client:
                resp = await client.get(f"/v1/charges/{order_id}")
        except httpx.HTTPError as exc:
            return PaymentResult("unknown", detail=f"network error: {type(exc).__name__}")
        if resp.status_code == 404:
            return PaymentResult("unknown", detail="not found at gateway")
        data = self._verified(resp)
        if data is None:
            return PaymentResult("unknown", detail="unsigned or badly signed gateway response")
        return self._result(data)
