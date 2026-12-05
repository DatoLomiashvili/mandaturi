"""Payment adapters: Flitt signature against the docs, Flitt request/response handling,
and the mock adapter's signature check."""

from __future__ import annotations

import json

import httpx
import pytest

from app.payments import ChargeRequest, PaymentResult, confirms
from app.payments.flitt import FlittAdapter, FlittConfigError, signature, verify
from app.payments.mock import MockGatewayAdapter

from .fakes import GATEWAY_SECRET, FakeGateway


class TestFlittSignature:
    def test_documented_status_example(self):
        # docs.flitt.com "Get order status" example request. Its signature
        # bb0798a5... reproduces with the older test merchant id 1396424 (the docs'
        # example predates the current 1549901), which pins the algorithm itself.
        params = {"order_id": "TestOrder2", "version": "1.0.1", "merchant_id": "1396424"}
        assert signature("test", params) == "bb0798a53ab63eb99584859ba46deb9d461b3993"

    def test_documented_signing_string_rules(self):
        # "test|1000|GEL|1549901|Test payment|TestOrder2|http://myshop/callback/" per the docs
        import hashlib
        params = {"server_callback_url": "http://myshop/callback/", "order_id": "TestOrder2", "currency": "GEL",
                  "merchant_id": 1549901, "order_desc": "Test payment", "amount": 1000}
        expected = hashlib.sha1(b"test|1000|GEL|1549901|Test payment|TestOrder2|http://myshop/callback/").hexdigest()
        assert signature("test", params) == expected

    def test_empty_and_none_skipped_zero_kept(self):
        a = signature("k", {"a": "1", "b": "", "c": None, "d": 0})
        b = signature("k", {"a": "1", "d": "0"})
        assert a == b

    def test_signature_fields_excluded(self):
        p = {"a": "1"}
        assert signature("k", p) == signature("k", p | {"signature": "x", "response_signature_string": "y"})

    def test_verify(self):
        p = {"order_id": "o", "amount": "100"}
        p["signature"] = signature("test", p)
        assert verify("test", p)
        assert not verify("test", p | {"amount": "1"})
        assert not verify("test", {"order_id": "o"})

    def test_production_merchant_refused(self):
        with pytest.raises(FlittConfigError):
            FlittAdapter("1234567", "secret", rectoken=lambda: "t")


def flitt_transport(order_status: str = "approved", tamper: bool = False, amount: str = "1800"):
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)["request"]
        seen.append({"path": request.url.path, **body})
        sent_sig = body.pop("signature")
        assert sent_sig == signature("test", body), "request must carry a valid signature"
        resp = {"order_id": body["order_id"], "merchant_id": 1549901, "amount": amount, "currency": "GEL",
                "order_status": order_status, "response_status": "success", "payment_id": 777, "rrn": ""}
        resp["signature"] = signature("tampered" if tamper else "test", resp)
        return httpx.Response(200, json={"response": resp})

    return httpx.MockTransport(handler), seen


REQ = ChargeRequest(order_id="mnd-abc", amount=1800, currency="GEL", description="d", payment_method="card")


class TestFlittAdapter:
    async def test_recurring_charge_and_status(self):
        transport, seen = flitt_transport()
        a = FlittAdapter("1549901", "test", rectoken=lambda: "rt-1", transport=transport)
        res = await a.charge(REQ)
        assert res.status == "approved" and res.amount == 1800
        assert seen[0]["path"] == "/api/recurring/" and seen[0]["rectoken"] == "rt-1"
        st = await a.status("mnd-abc")
        assert confirms(st, REQ)
        assert seen[1]["path"] == "/api/status/order_id" and seen[1]["version"] == "1.0.1"

    async def test_tampered_response_is_unknown(self):
        transport, _ = flitt_transport(tamper=True)
        a = FlittAdapter("1549901", "test", rectoken=lambda: "rt-1", transport=transport)
        assert (await a.charge(REQ)).status == "unknown"

    @pytest.mark.parametrize("flitt, ours", [("declined", "declined"), ("expired", "declined"),
                                             ("processing", "pending"), ("created", "pending")])
    async def test_status_mapping(self, flitt, ours):
        transport, _ = flitt_transport(order_status=flitt)
        a = FlittAdapter("1549901", "test", rectoken=lambda: "rt", transport=transport)
        assert (await a.status("o")).status == ours

    async def test_amount_mismatch_does_not_confirm(self):
        transport, _ = flitt_transport(amount="100")
        a = FlittAdapter("1549901", "test", rectoken=lambda: "rt", transport=transport)
        assert not confirms(await a.status("mnd-abc"), REQ)

    async def test_failure_response_is_unknown_not_declined(self):
        transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"response": {
            "response_status": "failure", "error_code": 1002, "error_message": "Application error"}}))
        a = FlittAdapter("1549901", "test", rectoken=lambda: "rt", transport=transport)
        assert (await a.charge(REQ)).status == "unknown"

    async def test_no_card_enrolled(self):
        a = FlittAdapter("1549901", "test", rectoken=lambda: None)
        assert (await a.charge(REQ)).status == "declined"

    async def test_credit_not_supported(self):
        a = FlittAdapter("1549901", "test", rectoken=lambda: "rt")
        res = await a.charge(ChargeRequest("o", 1, "GEL", "d", "credit"))
        assert res.status == "declined"


class TestMockAdapter:
    def adapter(self, gw, secret=GATEWAY_SECRET, token="tok_ok"):
        return MockGatewayAdapter("http://gw", secret, token=lambda: token, callback_url="http://control/cb",
                                  transport=gw.transport())

    async def test_created_is_not_paid_until_the_status_says_so(self):
        gw = FakeGateway()
        a = self.adapter(gw)
        created = await a.charge(REQ)
        assert created.status == "pending" and created.provider_ref
        assert confirms(await a.status(REQ.order_id, created.provider_ref), REQ)
        assert confirms(await a.status(REQ.order_id), REQ)  # found by our own order id too

    async def test_wrong_secret_is_unknown(self):
        assert (await self.adapter(FakeGateway(), secret="other-secret").charge(REQ)).status == "unknown"

    async def test_timeout_is_unknown(self):
        assert (await self.adapter(FakeGateway(), token="tok_timeout").charge(REQ)).status == "unknown"

    async def test_another_orders_payment_does_not_confirm_this_one(self):
        gw = FakeGateway()
        a = self.adapter(gw)
        created = await a.charge(REQ)
        assert (await a.status("some-other-order", created.provider_ref)).status == "unknown"

    async def test_refund(self):
        gw = FakeGateway()
        a = self.adapter(gw)
        created = await a.charge(REQ)
        done = await a.refund(REQ.order_id, created.provider_ref, 500, "rf-1")
        again = await a.refund(REQ.order_id, created.provider_ref, 500, "rf-1")
        assert done.ok and done.returned_total == 500 and again.returned_total == 500
        assert (await a.refund(REQ.order_id, None, 500, "rf-2")).ok is False


def test_tetri_and_gel_convert_exactly():
    from app.payments.mock import gel_to_tetri, tetri_to_gel

    assert tetri_to_gel(4850) == 48.5 and tetri_to_gel(1) == 0.01 and tetri_to_gel(123456789) == 1234567.89
    assert gel_to_tetri(48.5) == 4850 and gel_to_tetri(0.07) == 7 and gel_to_tetri(19.99) == 1999
    assert all(gel_to_tetri(tetri_to_gel(n)) == n for n in range(0, 20000, 7))
    assert gel_to_tetri(1.005) is None and gel_to_tetri(-1) is None and gel_to_tetri(True) is None
    assert gel_to_tetri("abc") is None and gel_to_tetri(None) is None
    with pytest.raises(ValueError):
        tetri_to_gel(1.5)  # type: ignore[arg-type]


def test_confirms_requires_amount_and_currency():
    assert confirms(PaymentResult("approved", amount=1800, currency="GEL"), REQ)
    assert not confirms(PaymentResult("approved", amount=1800, currency="USD"), REQ)
    assert not confirms(PaymentResult("approved", amount=None, currency="GEL"), REQ)
    assert not confirms(PaymentResult("pending", amount=1800, currency="GEL"), REQ)
