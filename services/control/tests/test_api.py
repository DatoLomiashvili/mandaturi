"""HTTP layer: network guard, CSRF guard, bearer auth, request schemas, a full HTTP flow."""

from __future__ import annotations

import dataclasses

import httpx
import pytest

from app.api import build_agent_app, build_ui_app
from app.mandates import public_jwk, sign_open_mandate

from .harness import Harness

AGENT_IP = "10.9.0.10"
BROWSER_IP = "10.9.1.1"
ORIGIN = "http://localhost:47801"


@pytest.fixture
async def h() -> Harness:
    h = Harness()
    h.control.settings = dataclasses.replace(h.control.settings, agent_ip=AGENT_IP)
    return h


def client(app, ip: str, **headers) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=(ip, 5555)),
                             base_url="http://control", headers=headers)


async def test_health_open_on_both(h):
    async with client(build_ui_app(h.control), BROWSER_IP) as ui, client(build_agent_app(h.control), "1.2.3.4") as ag:
        assert (await ui.get("/health")).json() == {"status": "ok"}
        assert (await ag.get("/health")).status_code == 200


async def test_agent_address_cannot_use_ui_api(h):
    async with client(build_ui_app(h.control), AGENT_IP) as c:
        r = await c.post("/users/demo-user/keys", json={"jwk": public_jwk(h.agent_key).model_dump()})
        assert r.status_code == 403 and r.json()["error"] == "forbidden_for_agent"
        assert (await c.post("/approvals/apr-1/resolve", json={"token": "x" * 20})).status_code == 403
        assert (await c.get("/audit")).status_code == 403
    assert h.control.store.user_key_count("demo-user") == 0


async def test_agent_api_only_from_agent_address_with_token(h):
    app = build_agent_app(h.control)
    body = {"name": "a", "jwk": public_jwk(h.agent_key).model_dump()}
    async with client(app, BROWSER_IP, authorization="Bearer link") as c:
        assert (await c.post("/agent/v1/register", json=body)).status_code == 403
    async with client(app, AGENT_IP) as c:
        assert (await c.post("/agent/v1/register", json=body)).status_code == 401
    async with client(app, AGENT_IP, authorization="Bearer wrong") as c:
        assert (await c.post("/agent/v1/register", json=body)).status_code == 401
    async with client(app, AGENT_IP, authorization="Bearer link") as c:
        assert (await c.post("/agent/v1/register", json=body)).status_code == 200


async def test_csrf_guard(h):
    jwk = public_jwk(h.user_key).model_dump()
    async with client(build_ui_app(h.control), BROWSER_IP) as c:
        r = await c.post("/users/demo-user/keys", content=b'{"jwk": {}}',
                         headers={"content-type": "text/plain"})
        assert r.status_code == 415
        r = await c.post("/users/demo-user/keys", json={"jwk": jwk}, headers={"origin": "https://evil.example"})
        assert r.status_code == 403
        r = await c.put("/wallet", json={"provider": "mock", "mock_token": "tok_declined"},
                        headers={"origin": "https://evil.example"})
        assert r.status_code == 403
        r = await c.post("/users/demo-user/keys", json={"jwk": jwk}, headers={"origin": ORIGIN})
        assert r.status_code == 200


async def test_extra_fields_rejected(h):
    async with client(build_ui_app(h.control), BROWSER_IP) as c:
        r = await c.put("/wallet", json={"provider": "mock", "admin": True})
        assert r.status_code == 422


async def test_flitt_return_without_valid_signature_is_refused(h):
    async with client(build_ui_app(h.control), "1.1.1.1") as c:
        r = await c.post("/wallet/flitt/return", data={"order_status": "approved", "rectoken": "abc", "signature": "0" * 40})
        assert r.status_code == 303 and r.headers["location"].endswith("flitt=failed")
    assert h.control.wallet()["flitt_ready"] is False


async def test_flitt_return_needs_our_pending_order_and_server_confirmation(h):
    """The Flitt test secret is public: a correctly signed post-back proves nothing by itself."""
    from app.payments.flitt import signature

    h.control.settings = dataclasses.replace(h.control.settings, flitt_merchant_id="1549901", flitt_secret_key="test")

    def signed(**p):
        return p | {"signature": signature("test", p)}

    forged = signed(order_id="mnd-enrol-attacker", order_status="approved", rectoken="attacker-token")
    assert await h.control.flitt_finish_enrolment(forged) is False  # no enrolment pending

    with h.control.db.transaction():
        h.control.store.set_setting("flitt_pending_enrolment", "mnd-enrol-ours")
    status_calls = []

    def flitt(request: httpx.Request) -> httpx.Response:
        status_calls.append(request.url.path)
        resp = {"order_id": "mnd-enrol-ours", "order_status": "approved", "response_status": "success",
                "amount": "100", "currency": "GEL", "merchant_id": 1549901}
        return httpx.Response(200, json={"response": resp | {"signature": signature("test", resp)}})

    h.control.payment_transport = httpx.MockTransport(flitt)
    assert await h.control.flitt_finish_enrolment(signed(order_id="mnd-enrol-other", order_status="approved",
                                                         rectoken="t")) is False
    good = signed(order_id="mnd-enrol-ours", order_status="approved", rectoken="real-token", masked_card="444455XXXXXX1111")
    # the wrong order above did not consume the pending enrolment
    assert await h.control.flitt_finish_enrolment(good) is True
    assert status_calls == ["/api/status/order_id"]
    assert h.control.wallet()["flitt_ready"] is True
    assert await h.control.flitt_finish_enrolment(good) is False  # single use


async def test_full_flow_over_http(h):
    ui_app, ag_app = build_ui_app(h.control), build_agent_app(h.control)
    async with client(ui_app, BROWSER_IP) as ui, client(ag_app, AGENT_IP, authorization="Bearer link") as ag:
        assert (await ui.post("/users/demo-user/keys", json={"jwk": public_jwk(h.user_key).model_dump()})).status_code == 200
        assert (await ag.post("/agent/v1/register", json={"name": "mandaturi-agent", "jwk": public_jwk(h.agent_key).model_dump()})).status_code == 200
        cnf_jwk = (await ui.get("/agents")).json()[0]["jwk"]
        assert cnf_jwk == public_jwk(h.agent_key).model_dump()

        token = sign_open_mandate(h.open_mandate(), h.user_key)
        r = await ui.post("/mandates", json={"token": token})
        assert r.status_code == 200 and r.json()["status"] == "active"

        found = (await ag.post("/agent/v1/search", json={"mandate_id": "m-001", "query": ""})).json()["products"]
        assert {p["sku"] for p in found} >= {"bk-101", "el-1"} and "el-bad" not in {p["sku"] for p in found}

        co = (await ag.post("/agent/v1/checkouts", json={"mandate_id": "m-001", "merchant": "tsignebi",
                                                          "items": [{"sku": "bk-900", "quantity": 1}]})).json()["checkout"]
        from app.models import Checkout
        out = (await ag.post("/agent/v1/payments", json={"closed_mandate": h.closed(Checkout.model_validate(co))})).json()
        assert out["decision"] == "ask"

        pending = (await ui.get("/approvals", params={"status": "pending"})).json()
        assert pending[0]["cart_hash"] == out["cart_hash"]
        aid = pending[0]["approval_id"]
        r = await ui.post(f"/approvals/{aid}/resolve", json={"token": h.approval_token(aid, out["cart_hash"])})
        assert r.json()["payment"]["status"] == "approved"

        status = (await ag.get(f"/agent/v1/payments/{out['cart_hash']}")).json()
        assert status["approval"]["status"] == "approved"
        v = (await ui.get("/audit/verify")).json()
        assert v["ok"] and v["entries_checked"] > 5


async def test_activity_over_http(h):
    ui_app, ag_app = build_ui_app(h.control), build_agent_app(h.control)
    async with client(ui_app, BROWSER_IP) as ui, client(ag_app, AGENT_IP, authorization="Bearer link") as ag:
        r = await ag.post("/agent/v1/register", json={"name": "claude-mcp", "jwk": public_jwk(h.agent_key).model_dump()})
        kid = r.json()["kid"]
        r = await ag.post("/agent/v1/activity", json={"agent_kid": kid, "kind": "web_search", "query": "site:zoommer.ge hub",
                                                      "shops": ["zoommer.ge"]})
        assert r.status_code == 200 and r.json()["entry"]["kind"] == "web_search"
        assert (await ag.post("/agent/v1/activity", json={"agent_kid": kid, "kind": "pay"})).status_code == 422
        r = await ag.post("/agent/v1/lookup", json={"url": "https://zoommer.ge/en/it/anker-hub-p55835", "agent_kid": kid})
        assert r.status_code == 200
        [trail] = (await ui.get("/activity")).json()
        assert [e["kind"] for e in trail["entries"]] == ["web_search", "lookup"]
        assert (await ag.post("/agent/v1/activity", json={"agent_kid": kid, "kind": "start"})).status_code == 200
        assert (await ui.get("/activity")).json() == []  # a new search starts empty


async def test_sse_backlog_and_resume(h):
    h.control.events.publish("x", n=1)
    h.control.events.publish("x", n=2)
    gen = h.control.events.stream(last_id=1)
    assert (await gen.__anext__()).startswith("retry:")
    nxt = await gen.__anext__()
    assert nxt.startswith("id: 2\n") and '"n": 2' in nxt
    await gen.aclose()
