"""Flitt adapter, TEST MODE ONLY.

Source: https://docs.flitt.com (testing, create order, recurring, order status,
signature, order parameters), read on 2026-12-04.

Flow
1. Card enrolment (once, the user is present): POST /api/checkout/url with
   required_rectoken=Y and verification=Y. The user enters a Flitt TEST card on
   Flitt's own page; card data never touches our system. Flitt posts the signed
   result to our response_url; we verify the signature and keep the rectoken.
2. Agent purchase (user not present): POST /api/recurring/ with the rectoken.
3. Every result is confirmed with POST /api/status/order_id before it counts as paid.

Signature (docs: "Signature"): SHA-1 over
    secret | value1 | value2 | ...
with parameters sorted by name, empty/None values and `signature`,
`response_signature_string` left out, lowercase hex. Verified against the documented
order-status example (it was produced with the older test merchant 1396424;
see tests/test_payments.py).
"""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Callable, Mapping
from typing import Any

import httpx

from .base import ChargeRequest, PaymentResult, RefundResult

BASE_URL = "https://pay.flitt.com"
TEST_MERCHANT_ID = "1549901"  # documented public test merchant (purchases)
TEST_SECRET_KEY = "test"  # documented test secret key for purchases
API_VERSION = "1.0.1"
EXCLUDED = {"signature", "response_signature_string"}

STATUS_MAP = {
    "approved": "approved",
    "declined": "declined",
    "expired": "declined",
    "reversed": "declined",
    "created": "pending",
    "processing": "pending",
}


class FlittConfigError(Exception):
    pass


def _value(v: Any) -> str:
    if isinstance(v, bool):
        return "Y" if v else "N"
    return str(v)


def signature(secret: str, params: Mapping[str, Any]) -> str:
    values = [
        _value(params[k])
        for k in sorted(params)
        if k not in EXCLUDED and params[k] is not None and _value(params[k]) != ""
    ]
    return hashlib.sha1("|".join([secret, *values]).encode("utf-8")).hexdigest()


def verify(secret: str, params: Mapping[str, Any]) -> bool:
    received = params.get("signature")
    if not isinstance(received, str) or not received:
        return False
    return hmac.compare_digest(received.lower(), signature(secret, params))


class FlittAdapter:
    name = "flitt"

    def __init__(self, merchant_id: str, secret: str, rectoken: Callable[[], str | None],
                 base_url: str = BASE_URL, timeout: float = 15.0,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        if str(merchant_id) != TEST_MERCHANT_ID:
            # Hard rule: no production keys. Only the documented test merchant is accepted.
            raise FlittConfigError("only Flitt's public test merchant is allowed in this project")
        self.merchant_id = str(merchant_id)
        self.secret = secret
        self.rectoken = rectoken
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.transport = transport

    async def _post(self, path: str, params: dict[str, Any]) -> dict[str, Any] | None:
        params = {k: v for k, v in params.items() if v is not None}
        params["signature"] = signature(self.secret, params)
        async with httpx.AsyncClient(base_url=self.base_url, timeout=self.timeout, transport=self.transport) as c:
            resp = await c.post(path, json={"request": params})
        data = resp.json()
        response = data.get("response") if isinstance(data, dict) else None
        return response if isinstance(response, dict) else None

    def _result(self, response: dict[str, Any] | None) -> PaymentResult:
        if response is None:
            return PaymentResult("unknown", detail="malformed response")
        if response.get("response_status") == "failure":
            # A failure is usually a rejected request, but it can also be a transient
            # error or "order already exists" after a lost response. We cannot tell
            # safely, so it stays "unknown" and keeps counting against the budget.
            return PaymentResult(
                "unknown",
                detail=f"flitt error {response.get('error_code')}: {response.get('error_message')}",
            )
        if not verify(self.secret, response):
            return PaymentResult("unknown", detail="response signature invalid")
        status = STATUS_MAP.get(str(response.get("order_status")), "unknown")
        try:
            amount = int(response.get("amount"))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            amount = None
        return PaymentResult(
            status=status,  # type: ignore[arg-type]
            provider_ref=str(response.get("payment_id") or "") or None,
            detail=str(response.get("order_status") or ""),
            amount=amount,
            currency=str(response.get("currency") or "") or None,
        )

    async def charge(self, req: ChargeRequest) -> PaymentResult:
        if req.payment_method != "card":
            return PaymentResult("declined", detail="Flitt test mode supports card payments only here")
        token = self.rectoken()
        if not token:
            return PaymentResult("declined", detail="no saved test card: enrol a Flitt test card first")
        params = {
            "order_id": req.order_id,
            "order_desc": req.description[:1024],
            "currency": req.currency,
            "amount": req.amount,
            "rectoken": token,
            "merchant_id": self.merchant_id,
        }
        try:
            return self._result(await self._post("/api/recurring/", params))
        except httpx.TimeoutException:
            return PaymentResult("unknown", detail="timeout")
        except (httpx.HTTPError, ValueError) as exc:
            return PaymentResult("unknown", detail=f"error: {type(exc).__name__}")

    async def refund(self, order_id: str, provider_ref: str | None, amount: int, refund_id: str) -> RefundResult:
        return RefundResult(False, detail="refunds are not implemented for Flitt in this build")

    async def status(self, order_id: str, provider_ref: str | None = None) -> PaymentResult:
        params = {"order_id": order_id, "merchant_id": self.merchant_id, "version": API_VERSION}
        try:
            return self._result(await self._post("/api/status/order_id", params))
        except (httpx.HTTPError, ValueError) as exc:
            return PaymentResult("unknown", detail=f"error: {type(exc).__name__}")

    async def start_enrolment(self, order_id: str, response_url: str, amount: int = 100) -> str:
        """Create a hosted checkout that verifies a test card and returns a rectoken."""
        params = {
            "order_id": order_id,
            "order_desc": "Mandaturi test card verification",
            "currency": "GEL",
            "amount": amount,
            "merchant_id": self.merchant_id,
            "required_rectoken": "Y",
            "verification": "Y",
            "response_url": response_url,
            "version": API_VERSION,
        }
        response = await self._post("/api/checkout/url", params)
        if not response or response.get("response_status") != "success" or not response.get("checkout_url"):
            raise FlittConfigError(f"enrolment failed: {response}")
        return str(response["checkout_url"])
