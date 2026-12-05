from __future__ import annotations

import asyncio

import httpx
import pytest

from app.server import CLIENT_ID, build_app

SECRET, APIKEY = "s", "k"


def body(token="tok_ok", merchant_id="o-1", total=18.0):
    return {"amount": {"currency": "GEL", "total": total}, "returnurl": "http://shop/return",
            "callbackUrl": "http://control/payments/callback", "merchantPaymentId": merchant_id, "test_token": token}


class Bank:
    """The mock, a client that is already logged in, and the callbacks it sent."""

    def __init__(self) -> None:
        self.callbacks: list[tuple[str, str]] = []

        async def record(url: str, pay_id: str) -> None:
            self.callbacks.append((url, pay_id))

        app = build_app(SECRET, APIKEY, callback_delay=0.05, timeout_delay=0.5, settle_delay=0.2, expire_delay=0.2,
                        send_callback=record)
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://bank")

    async def login(self) -> None:
        r = await self.http.post("/v1/tpay/access-token", data={"client_id": CLIENT_ID, "client_secret": SECRET},
                                 headers={"apikey": APIKEY})
        self.http.headers.update({"Authorization": f"Bearer {r.json()['access_token']}", "apikey": APIKEY})

    async def status(self, pay_id: str) -> dict:
        return (await self.http.get(f"/v1/tpay/payments/{pay_id}")).json()


@pytest.fixture
async def bank():
    b = Bank()
    await b.login()
    return b


async def test_wrong_credentials_get_no_token_and_no_access():
    b = Bank()
    r = await b.http.post("/v1/tpay/access-token", data={"client_id": CLIENT_ID, "client_secret": "wrong"},
                          headers={"apikey": APIKEY})
    assert r.status_code == 401
    assert (await b.http.post("/v1/tpay/payments", json=body())).status_code == 401


async def test_created_then_succeeded_with_a_callback_that_carries_only_the_id(bank):
    created = (await bank.http.post("/v1/tpay/payments", json=body())).json()
    assert created["status"] == "Created" and created["links"][0]["rel"] == "approval_url"
    assert (await bank.status(created["payId"]))["status"] == "Created"  # nothing is paid yet
    await asyncio.sleep(0.1)
    assert bank.callbacks == [("http://control/payments/callback", created["payId"])]
    paid = await bank.status(created["payId"])
    assert paid["status"] == "Succeeded" and paid["amount"] == 18.0 and paid["merchantPaymentId"] == "o-1"


async def test_declined(bank):
    pay_id = (await bank.http.post("/v1/tpay/payments", json=body("tok_declined"))).json()["payId"]
    await asyncio.sleep(0.1)
    failed = await bank.status(pay_id)
    assert failed["status"] == "Failed" and failed["resultCode"] == "insufficient_funds"
    assert len(bank.callbacks) == 1


async def test_a_retry_is_the_same_payment_and_another_amount_is_refused(bank):
    a = (await bank.http.post("/v1/tpay/payments", json=body())).json()
    b = (await bank.http.post("/v1/tpay/payments", json=body())).json()
    assert a["payId"] == b["payId"]
    assert (await bank.http.post("/v1/tpay/payments", json=body(total=1.0))).status_code == 409
    await asyncio.sleep(0.1)
    assert len(bank.callbacks) == 1  # one payment, one callback


async def test_timeout_moves_the_money_without_a_reply_or_a_callback(bank):
    # ASGITransport ignores HTTP timeouts, so the client-side timeout is simulated here
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(bank.http.post("/v1/tpay/payments", json=body("tok_timeout")), 0.1)
    await asyncio.sleep(0.6)
    found = (await bank.http.get("/v1/tpay/payments", params={"merchantPaymentId": "o-1"})).json()
    assert found["status"] == "Succeeded" and bank.callbacks == []


async def test_no_callback_and_no_money_expires(bank):
    pay_id = (await bank.http.post("/v1/tpay/payments", json=body("tok_expired"))).json()["payId"]
    await asyncio.sleep(0.3)
    assert (await bank.status(pay_id))["status"] == "Expired" and bank.callbacks == []


async def test_card_numbers_and_unknown_fields_are_refused(bank):
    assert (await bank.http.post("/v1/tpay/payments", json=body("4444555566661111"))).status_code == 400
    assert (await bank.http.post("/v1/tpay/payments", json=body() | {"card_number": "4111"})).status_code == 422


async def test_cancel_full_partial_once_and_never_twice_for_one_key(bank):
    pay_id = (await bank.http.post("/v1/tpay/payments", json=body())).json()["payId"]
    cancel = f"/v1/tpay/payments/{pay_id}/cancel"
    assert (await bank.http.post(cancel, json={})).status_code == 400  # not paid yet
    await asyncio.sleep(0.1)
    part = await bank.http.post(cancel, json={"amount": 5.0}, headers={"Idempotency-Key": "r-1"})
    assert part.json()["status"] == "PartiallyRefunded" and part.json()["returnedAmount"] == 5.0
    again = await bank.http.post(cancel, json={"amount": 5.0}, headers={"Idempotency-Key": "r-1"})
    assert again.json() == part.json() and (await bank.status(pay_id))["returnedAmount"] == 5.0
    assert (await bank.http.post(cancel, json={"amount": 1.0})).status_code == 400  # a second partial
    assert (await bank.http.post(cancel, json={"amount": 99.0})).status_code == 400  # more than is left
    rest = await bank.http.post(cancel, json={})
    assert rest.json()["status"] == "Refunded" and rest.json()["returnedAmount"] == 18.0
