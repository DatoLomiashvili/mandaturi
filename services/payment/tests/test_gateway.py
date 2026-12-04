from __future__ import annotations

import asyncio
import hashlib
import hmac

import httpx
import pytest

from app.server import SIG_HEADER, build_app

SECRET = "s"


def body(token="tok_ok", order_id="o-1", amount=1800):
    return {"order_id": order_id, "amount": amount, "currency": "GEL", "token": token}


@pytest.fixture
def client():
    app = build_app(SECRET, timeout_delay=0.5, settle_delay=0.2)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://gw")


def check_sig(r: httpx.Response) -> None:
    assert r.headers[SIG_HEADER] == hmac.new(SECRET.encode(), r.content, hashlib.sha256).hexdigest()


async def test_ok_and_signed(client):
    r = await client.post("/v1/charges", json=body())
    check_sig(r)
    assert r.json()["status"] == "approved"


async def test_declined(client):
    assert (await client.post("/v1/charges", json=body("tok_declined"))).json()["status"] == "declined"


async def test_idempotent_no_double_charge(client):
    a = (await client.post("/v1/charges", json=body())).json()
    b = (await client.post("/v1/charges", json=body())).json()
    assert a["charge_id"] == b["charge_id"]


async def test_same_order_different_amount_refused(client):
    await client.post("/v1/charges", json=body())
    assert (await client.post("/v1/charges", json=body(amount=1))).status_code == 409


async def test_timeout_then_settles(client):
    # ASGITransport ignores HTTP timeouts, so the client-side timeout is simulated here
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(client.post("/v1/charges", json=body("tok_timeout")), 0.1)
    await asyncio.sleep(0.6)
    r = await client.get("/v1/charges/o-1")
    check_sig(r)
    assert r.json()["status"] == "approved"


async def test_unknown_token_and_card_numbers_refused(client):
    r = await client.post("/v1/charges", json=body("4444555566661111"))
    assert r.status_code == 400


async def test_extra_fields_refused(client):
    r = await client.post("/v1/charges", json=body() | {"card_number": "4111"})
    assert r.status_code == 422
