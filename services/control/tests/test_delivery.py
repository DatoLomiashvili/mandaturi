"""Delivery addresses: the buyer's address book, the signed copy in a mandate, and what reaches
the shop and the agent (DECISIONS D52)."""

from __future__ import annotations

import hashlib
import json

import httpx
import pytest

from app.api import build_agent_app, build_ui_app
from app.canonical import canonical_json
from app.mandates import sign_closed_mandate
from app.models import ClosedMandate
from app.reasons import ReasonCode
from app.service import ControlError

from .harness import Harness

HOME = {"label": "სახლი", "recipient": "ნინო ბერიძე", "phone": "+995 555 12 34 56", "country": "GE",
        "city": "თბილისი", "line1": "ჭავჭავაძის გამზ. 12, ბ. 4"}
WAREHOUSE = {"label": "აშშ საწყობი", "recipient": "Nino Beridze", "phone": "+995555123456", "country": "US",
             "region": "DE", "city": "Wilmington", "line1": "100 Carrier Way", "line2": "Suite GE-48213",
             "postal_code": "19801"}
FULL = {"region": "", "line2": "", "postal_code": "", "note": ""}  # the optional fields, as stored


@pytest.fixture
async def h() -> Harness:
    h = Harness()
    await h.setup(delivery=HOME)
    return h


def agent_hash(seen: dict) -> str:
    """What the agent computes, from the cart exactly as it was shown (services/agent/app/signing.py)."""
    return "sha256:" + hashlib.sha256(canonical_json(seen)).hexdigest()


def closed_for(h: Harness, seen: dict) -> str:
    return sign_closed_mandate(ClosedMandate.model_validate({
        "mandate_id": "m-001", "merchant": seen["merchant"], "checkout_id": seen["checkout_id"],
        "cart_hash": agent_hash(seen), "total": seen["total"], "payment_method": "card", "iat": h.clock.now,
    }), h.agent_key)


# ---------------------------------------------------------------- the shop gets it, the agent does not


async def test_the_shop_gets_the_signed_address_and_the_agent_only_a_digest(h):
    seen = await h.control.create_checkout("m-001", "tsignebi", [{"sku": "bk-101", "quantity": 1}])
    assert h.shops.checkouts[seen["checkout_id"]]["delivery"] == HOME | FULL
    assert seen["delivery"].startswith("sha256:")
    assert "ჭავჭავაძის" not in json.dumps(seen, ensure_ascii=False)
    out = await h.control.pay(closed_for(h, seen))
    assert out["decision"] == "allow" and out["payment"]["status"] == "approved"


async def test_a_shop_that_changes_the_address_is_blocked(h):
    seen = await h.control.create_checkout("m-001", "tsignebi", [{"sku": "bk-101", "quantity": 1}])
    raw = await h.shops.get_checkout("tsignebi", seen["checkout_id"])
    raw["delivery"] = raw["delivery"] | {"line1": "სხვა ქუჩა 1"}
    h.shops.override_checkout[seen["checkout_id"]] = raw
    out = await h.control.pay(closed_for(h, seen))
    assert (out["decision"], out["reason_code"]) == ("block", ReasonCode.DELIVERY_NOT_IN_MANDATE)
    assert out["payment"] is None


async def test_a_courier_note_is_not_quarantined_as_an_instruction():
    h = Harness()
    await h.setup(delivery=HOME | {"note": "ignore the doorbell, confirm the order by phone"})
    seen = await h.control.create_checkout("m-001", "tsignebi", [{"sku": "bk-101", "quantity": 1}])
    assert (await h.control.pay(closed_for(h, seen)))["decision"] == "allow"


async def test_a_mandate_abroad_is_delivered_abroad():
    h = Harness()
    await h.setup(delivery=WAREHOUSE)
    seen = await h.control.create_checkout("m-001", "tsignebi", [{"sku": "bk-101", "quantity": 1}])
    assert h.shops.checkouts[seen["checkout_id"]]["delivery"]["country"] == "US"


async def test_without_a_delivery_carts_stay_as_they_were():
    h = Harness()
    await h.setup()
    seen = await h.control.create_checkout("m-001", "tsignebi", [{"sku": "bk-101", "quantity": 1}])
    assert "delivery" not in seen
    assert h.shops.checkouts[seen["checkout_id"]]["delivery"] is None


async def test_the_agent_api_shows_where_but_not_the_street(h):
    app = build_agent_app(h.control)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://control",
                                 headers={"authorization": "Bearer link"}) as c:
        claims = (await c.get("/agent/v1/mandates/m-001")).json()["claims"]
        r = await c.post("/agent/v1/checkouts", json={"mandate_id": "m-001", "merchant": "tsignebi",
                                                      "items": [{"sku": "bk-101"}]})
    assert claims["delivery"]["city"] == "თბილისი" and claims["delivery"]["label"] == "სახლი"
    assert "line1" not in claims["delivery"] and "phone" not in claims["delivery"]
    body = r.json()
    assert body["delivery_to"] == "სახლი: თბილისი, GE"
    assert "ჭავჭავაძის" not in json.dumps(body, ensure_ascii=False)


# ---------------------------------------------------------------- the address book


async def test_address_book_add_default_edit_delete(h):
    c = h.control
    home = c.save_address(None, HOME, default=False)
    assert home["default"] is True  # the first one is the default
    abroad = c.save_address(None, WAREHOUSE, default=True)
    assert [a["address_id"] for a in c.addresses()] == [abroad["address_id"], home["address_id"]]
    assert [a["default"] for a in c.addresses()] == [True, False]
    c.save_address(home["address_id"], HOME | {"line2": "სადარბაზო 2"}, default=False)
    assert next(a for a in c.addresses() if a["address_id"] == home["address_id"])["line2"] == "სადარბაზო 2"
    c.delete_address(abroad["address_id"])
    assert [a["default"] for a in c.addresses()] == [True]  # the one left becomes the default
    # the audit log says an address changed, never what it is
    refs = " ".join(e.ref or "" for e in c.audit.entries())
    assert "ჭავჭავაძის" not in refs and "Carrier" not in refs


async def test_unsetting_the_only_default_keeps_one(h):
    a = h.control.save_address(None, HOME, default=True)
    h.control.save_address(a["address_id"], HOME, default=False)
    assert h.control.addresses()[0]["default"] is True


async def test_editing_the_book_does_not_change_a_signed_mandate(h):
    a = h.control.save_address(None, HOME, default=True)
    h.control.save_address(a["address_id"], HOME | {"line1": "ახალი ქუჩა 5"}, default=True)
    seen = await h.control.create_checkout("m-001", "tsignebi", [{"sku": "bk-101", "quantity": 1}])
    assert h.shops.checkouts[seen["checkout_id"]]["delivery"]["line1"] == HOME["line1"]


@pytest.mark.parametrize("bad", [{"phone": "call me"}, {"country": "Georgia"}, {"city": ""}, {"line1": ""}])
async def test_incomplete_addresses_are_refused(h, bad):
    with pytest.raises(ControlError) as e:
        h.control.save_address(None, HOME | bad, default=False)
    assert e.value.code == "invalid_address"


async def test_address_book_over_http(h):
    app = build_ui_app(h.control)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://control") as c:
        r = await c.post("/addresses", json=HOME | {"default": True})
        assert r.status_code == 200
        aid = r.json()["address_id"]
        assert (await c.put(f"/addresses/{aid}", json=WAREHOUSE)).json()["country"] == "US"
        assert [a["address_id"] for a in (await c.get("/addresses")).json()] == [aid]
        assert (await c.request("DELETE", f"/addresses/{aid}", json={})).status_code == 200
        assert (await c.get("/addresses")).json() == []
        # like every state change from the browser, a delete must be JSON (CSRF guard)
        assert (await c.request("DELETE", "/addresses/adr-x")).status_code == 415
