"""One interface for every payment provider.

Rules every adapter follows:
- Test credentials only. No real money, no real card data.
- A charge result is never trusted on its own: the caller confirms with status()
  (a separate, server-side request) before treating anything as paid.
- Timeouts and errors become "unknown", never "declined": an unknown payment may
  have gone through, so it keeps counting against the budget until resolved.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

PaymentStatus = Literal["approved", "declined", "pending", "unknown"]


@dataclass(frozen=True)
class ChargeRequest:
    order_id: str
    amount: int  # tetri
    currency: str
    description: str
    payment_method: str  # "card" | "credit"


@dataclass(frozen=True)
class PaymentResult:
    status: PaymentStatus
    provider_ref: str | None = None
    detail: str = ""
    amount: int | None = None
    currency: str | None = None


@dataclass(frozen=True)
class RefundResult:
    """ok=True: the bank returned the money. False: it refused. None: no answer, so nobody knows;
    the same refund_id can be sent again safely."""

    ok: bool | None
    detail: str = ""
    returned_total: int | None = None  # tetri returned on this payment in all, as the bank reports it


class PaymentAdapter(Protocol):
    name: str

    async def charge(self, req: ChargeRequest) -> PaymentResult: ...

    async def status(self, order_id: str, provider_ref: str | None = None) -> PaymentResult: ...

    async def refund(self, order_id: str, provider_ref: str | None, amount: int, refund_id: str) -> RefundResult: ...


def confirms(result: PaymentResult, req: ChargeRequest) -> bool:
    """A status counts as paid only if it is approved for exactly this amount and currency."""
    return (
        result.status == "approved"
        and result.amount == req.amount
        and (result.currency or "").upper() == req.currency.upper()
    )
