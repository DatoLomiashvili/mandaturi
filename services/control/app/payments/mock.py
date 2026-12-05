"""Adapter for the mock bank (services/payment), which is shaped like TBC's E-Commerce API.

Moving to TBC's sandbox means replacing this class: the flow is the same.
    1. access token (client id + secret, apikey header)
    2. create the payment -> "Created" and a payId; nothing is paid yet
    3. the bank calls back with only the payId (control's /payments/callback)
    4. GET the payment: the ONLY thing that says whether it was paid, for how much
    5. cancel = refund, full or partial

The create reply and the callback are never trusted on their own; `status()` is what counts.
The bank works in decimal GEL, control in integer tetri: the two functions below are the
only place where one becomes the other.

`test_token` (tok_ok / tok_declined / tok_timeout / tok_expired) stands in for the saved
card and comes from the wallet setting. It is this mock's addition, not TBC's.
"""

from __future__ import annotations

from collections.abc import Callable
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

import httpx

from .base import ChargeRequest, PaymentResult, RefundResult

CLIENT_ID = "mandaturi-test"

# TBC's statuses -> ours. A refunded payment was paid; what came back is tracked separately.
_STATUS = {
    "Succeeded": "approved", "Refunded": "approved", "PartiallyRefunded": "approved",
    "Failed": "declined", "Expired": "declined",
    "Created": "pending", "WaitingConfirm": "pending",
}


def tetri_to_gel(tetri: int) -> float:
    """12345 tetri -> 123.45, exactly (no float arithmetic on the way)."""
    if isinstance(tetri, bool) or not isinstance(tetri, int) or tetri < 0:
        raise ValueError("an amount is a non-negative integer number of tetri")
    return float(Decimal(tetri) / 100)


def gel_to_tetri(gel: Any) -> int | None:
    """123.45 -> 12345. None for anything that is not a clean amount with at most two decimals."""
    if isinstance(gel, bool) or not isinstance(gel, (int, float, str)):
        return None
    try:
        tetri = Decimal(str(gel)) * 100
    except ArithmeticError:
        return None
    if not tetri.is_finite() or tetri < 0 or tetri != tetri.quantize(Decimal(1), rounding=ROUND_HALF_UP):
        return None
    return int(tetri)


class MockGatewayAdapter:
    name = "mock"

    def __init__(self, base_url: str, secret: str, token: Callable[[], str], *, callback_url: str = "",
                 apikey: str = "dev-mock-apikey", return_url: str = "http://localhost/", timeout: float = 5.0,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self.secret = secret
        self.apikey = apikey
        self.token = token
        self.callback_url = callback_url
        self.return_url = return_url
        self.timeout = timeout
        self.transport = transport

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=self.base_url, timeout=self.timeout, transport=self.transport)

    async def _auth(self, client: httpx.AsyncClient) -> dict[str, str] | None:
        """Headers for an authorised call, or None if the bank refuses our credentials."""
        resp = await client.post("/v1/tpay/access-token", headers={"apikey": self.apikey},
                                 data={"client_id": CLIENT_ID, "client_secret": self.secret})
        if resp.status_code != 200:
            return None
        token = resp.json().get("access_token")
        return {"Authorization": f"Bearer {token}", "apikey": self.apikey} if isinstance(token, str) else None

    @staticmethod
    def _result(data: Any) -> PaymentResult:
        if not isinstance(data, dict):
            return PaymentResult("unknown", detail="unreadable bank response")
        status = data.get("status")
        return PaymentResult(
            status=_STATUS.get(status, "unknown"),  # type: ignore[arg-type]
            provider_ref=str(data.get("payId") or "") or None,
            detail=str(data.get("resultCode") or status or ""),
            amount=gel_to_tetri(data.get("amount")),
            currency=data.get("currency") if isinstance(data.get("currency"), str) else None,
        )

    async def charge(self, req: ChargeRequest) -> PaymentResult:
        body = {
            "amount": {"currency": req.currency, "total": tetri_to_gel(req.amount)},
            "returnurl": self.return_url,
            "callbackUrl": self.callback_url or None,
            "merchantPaymentId": req.order_id,
            "description": req.description[:200],
            "test_token": self.token(),
        }
        try:
            async with self._client() as client:
                headers = await self._auth(client)
                if headers is None:
                    return PaymentResult("unknown", detail="the bank refused our credentials")
                # the order id is also the idempotency key: a retry can never charge twice
                resp = await client.post("/v1/tpay/payments", json=body,
                                         headers=headers | {"Idempotency-Key": req.order_id})
        except httpx.TimeoutException:
            return PaymentResult("unknown", detail="timeout")
        except (httpx.HTTPError, ValueError) as exc:
            return PaymentResult("unknown", detail=f"network error: {type(exc).__name__}")
        if resp.status_code != 200:
            return PaymentResult("unknown", detail=f"bank answered {resp.status_code}")
        try:
            return self._result(resp.json())
        except ValueError:
            return PaymentResult("unknown", detail="unreadable bank response")

    async def status(self, order_id: str, provider_ref: str | None = None) -> PaymentResult:
        """Ask the bank. By payId when we have it; by our own order id when the create reply was lost."""
        try:
            async with self._client() as client:
                headers = await self._auth(client)
                if headers is None:
                    return PaymentResult("unknown", detail="the bank refused our credentials")
                if provider_ref:
                    resp = await client.get(f"/v1/tpay/payments/{provider_ref}", headers=headers)
                else:
                    resp = await client.get("/v1/tpay/payments", params={"merchantPaymentId": order_id}, headers=headers)
            if resp.status_code == 404:
                return PaymentResult("unknown", detail="not found at the bank")
            if resp.status_code != 200:
                return PaymentResult("unknown", detail=f"bank answered {resp.status_code}")
            data = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            return PaymentResult("unknown", detail=f"network error: {type(exc).__name__}")
        if isinstance(data, dict) and data.get("merchantPaymentId") not in (None, order_id):
            return PaymentResult("unknown", detail="the bank's payment belongs to another order")
        return self._result(data)

    async def refund(self, order_id: str, provider_ref: str | None, amount: int, refund_id: str) -> RefundResult:
        if not provider_ref:
            return RefundResult(False, detail="the bank's payment id is not known")
        try:
            async with self._client() as client:
                headers = await self._auth(client)
                if headers is None:
                    return RefundResult(False, detail="the bank refused our credentials")
                resp = await client.post(f"/v1/tpay/payments/{provider_ref}/cancel",
                                         json={"amount": tetri_to_gel(amount)},
                                         headers=headers | {"Idempotency-Key": refund_id})
            data = resp.json()
        except httpx.TimeoutException:
            return RefundResult(None, detail="timeout")
        except (httpx.HTTPError, ValueError) as exc:
            return RefundResult(None, detail=f"network error: {type(exc).__name__}")
        if resp.status_code != 200 or not isinstance(data, dict):
            detail = data.get("detail") if isinstance(data, dict) else None
            return RefundResult(False, detail=str(detail or f"bank answered {resp.status_code}")[:200])
        return RefundResult(True, detail=str(data.get("status") or ""), returned_total=gel_to_tetri(data.get("returnedAmount")))
