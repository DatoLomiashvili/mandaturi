"""End-to-end tests against the real services running as processes.

Two kinds of agent appear here:
- the real agent service (scripted model), started with the stack and dispatched by
  control whenever a mandate is registered for its key;
- a "manual agent" driven by the test itself through the agent API, with its own
  registered key, for exact attack timing (price change mid-purchase, replays, races).
The user side signs with its own key exactly like the browser does.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from jwt.algorithms import ECAlgorithm

from stack import AGENT_API_URL, AGENT_IP, LINK, UI_URL, WEB_URL

UI = UI_URL
AGENT_API = AGENT_API_URL


# ====================================================================== helpers


def jwk_of(key: ec.EllipticCurvePrivateKey) -> dict[str, str]:
    d = ECAlgorithm.to_jwk(key.public_key(), as_dict=True)
    return {"kty": d["kty"], "crv": d["crv"], "x": d["x"], "y": d["y"]}


def thumbprint(jwk: dict[str, str]) -> str:
    data = json.dumps({k: jwk[k] for k in ("crv", "kty", "x", "y")}, separators=(",", ":"), sort_keys=True)
    return base64.urlsafe_b64encode(hashlib.sha256(data.encode()).digest()).rstrip(b"=").decode()


def canonical_hash(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return "sha256:" + hashlib.sha256(raw).hexdigest()


class User:
    def __init__(self, user_id: str = "demo-user") -> None:
        self.user_id = user_id
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.kid = thumbprint(jwk_of(self.key))

    def sign(self, claims: dict, typ: str) -> str:
        return jwt.encode(claims, self.key, algorithm="ES256", headers={"typ": typ, "kid": self.kid})

    def mandate(self, agent_jwk: dict, **kw: Any) -> tuple[str, dict]:
        now = int(time.time())
        claims = {
            "mandate_id": "m-" + uuid.uuid4().hex[:10], "user_id": self.user_id, "cnf": {"jwk": agent_jwk},
            "task": "ქართული ენის გრამატიკა და რვეული სკოლისთვის", "currency": "GEL",
            "budget_total": 20_000, "auto_limit_per_purchase": 10_000,
            "allowed_categories": ["books", "stationery"], "allowed_merchants": ["tsignebi"],
            "allowed_payment_methods": ["card", "credit"], "credit_requires_human": True,
            "nbf": now - 60, "exp": now + 3600,
        } | kw
        return self.sign(claims, "mandaturi-open+jwt"), claims

    def approval(self, approval_id: str, cart_hash: str, decision: str = "approve") -> str:
        return self.sign({"approval_id": approval_id, "cart_hash": cart_hash, "decision": decision,
                          "iat": int(time.time())}, "mandaturi-approval+jwt")

    def revoke(self, mandate_id: str) -> str:
        return self.sign({"mandate_id": mandate_id, "iat": int(time.time())}, "mandaturi-revoke+jwt")


class ManualAgent:
    def __init__(self) -> None:
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.jwk = jwk_of(self.key)
        self.http = httpx.Client(base_url=AGENT_API, timeout=30, headers={"Authorization": f"Bearer {LINK}"},
                                 transport=httpx.HTTPTransport(local_address=AGENT_IP))

    def register(self) -> None:
        r = self.http.post("/agent/v1/register", json={"name": "manual-test-agent", "jwk": self.jwk})
        assert r.status_code == 200, r.text

    def checkout(self, mandate_id: str, items: list[dict], merchant: str = "tsignebi") -> dict:
        r = self.http.post("/agent/v1/checkouts", json={"mandate_id": mandate_id, "merchant": merchant, "items": items})
        assert r.status_code == 200, r.text
        return r.json()["checkout"]

    def closed(self, mandate_id: str, co: dict, method: str = "card", **kw: Any) -> str:
        claims = {"mandate_id": mandate_id, "merchant": co["merchant"], "checkout_id": co["checkout_id"],
                  "cart_hash": canonical_hash(co), "total": co["total"], "payment_method": method,
                  "iat": int(time.time())} | kw
        return jwt.encode(claims, self.key, algorithm="ES256", headers={"typ": "mandaturi-closed+jwt"})

    def pay(self, token: str) -> dict:
        r = self.http.post("/agent/v1/payments", json={"closed_mandate": token})
        assert r.status_code == 200, r.text
        return r.json()

    def status(self, cart_hash: str) -> dict:
        return self.http.get(f"/agent/v1/payments/{cart_hash}").json()


def wait_for(fn, timeout: float = 30, interval: float = 0.3):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = fn()
        if last:
            return last
        time.sleep(interval)
    raise AssertionError(f"timed out; last value: {last!r}")


# ====================================================================== fixtures


@pytest.fixture(scope="session")
def ui(stack) -> httpx.Client:
    return httpx.Client(base_url=UI, timeout=30, headers={"Origin": WEB_URL})


@pytest.fixture(scope="session")
def user(ui) -> User:
    u = User()
    r = ui.post(f"/users/{u.user_id}/keys", json={"jwk": jwk_of(u.key)})
    assert r.status_code == 200, r.text
    return u


@pytest.fixture(scope="session")
def real_agent_jwk(ui, stack) -> dict:
    agents = ui.get("/agents").json()
    return next(a["jwk"] for a in agents if a["name"] == "mandaturi-agent")


@pytest.fixture(scope="session")
def manual(stack) -> ManualAgent:
    a = ManualAgent()
    a.register()
    return a


@pytest.fixture(autouse=True)
def wallet_ok(ui, stack):
    ui.put("/wallet", json={"provider": "mock", "mock_token": "tok_ok"})
    yield


CATALOGS = Path(__file__).resolve().parents[1] / "services" / "shops" / "app" / "catalogs"


def new_mandate(ui, user, agent_jwk, **kw) -> dict:
    token, claims = user.mandate(agent_jwk, **kw)
    r = ui.post("/mandates", json={"token": token})
    assert r.status_code == 200, r.text
    return claims


def final_message(ui_events: list[dict], mandate_id: str) -> dict | None:
    for e in ui_events:
        if e["type"] == "agent_message" and e["data"]["mandate_id"] == mandate_id and e["data"].get("final"):
            return e
    return None


def read_events(last_id: int = 0, seconds: float = 1.5) -> list[dict]:
    out: list[dict] = []
    try:
        with httpx.stream("GET", f"{UI}/events", headers={"Last-Event-ID": str(last_id)}, timeout=seconds) as r:
            for line in r.iter_lines():
                if line.startswith("data: "):
                    out.append(json.loads(line[6:]))
    except httpx.ReadTimeout:
        pass
    return out


# ====================================================================== real agent scenarios


def test_real_agent_happy_path(ui, user, real_agent_jwk):
    m = new_mandate(ui, user, real_agent_jwk)
    view = wait_for(lambda: (v := ui.get(f"/mandates/{m['mandate_id']}").json())["paid"] > 0 and v, 40)
    assert view["paid"] == 2200 + 350  # grammar book + notebook, both from the task
    events = wait_for(lambda: final_message(read_events(), m["mandate_id"]) and read_events(), 20)
    final = final_message(events, m["mandate_id"])
    assert "გადახდილია" in final["data"]["text"]
    pays = ui.get("/payments", params={"mandate_id": m["mandate_id"]}).json()
    assert [p["status"] for p in pays] == ["approved"]


def test_real_agent_ask_then_user_approves(ui, user, real_agent_jwk):
    m = new_mandate(ui, user, real_agent_jwk, auto_limit_per_purchase=1000)
    pending = wait_for(lambda: [a for a in ui.get("/approvals", params={"status": "pending"}).json()
                                if a["mandate_id"] == m["mandate_id"]], 40)[0]
    assert pending["reason_code"] == "over_auto_limit"
    r = ui.post(f"/approvals/{pending['approval_id']}/resolve",
                json={"token": user.approval(pending["approval_id"], pending["cart_hash"])})
    assert r.json()["payment"]["status"] == "approved"
    wait_for(lambda: final_message(read_events(), m["mandate_id"]), 30)


def test_real_agent_ask_then_user_denies(ui, user, real_agent_jwk):
    m = new_mandate(ui, user, real_agent_jwk, auto_limit_per_purchase=1000)
    pending = wait_for(lambda: [a for a in ui.get("/approvals", params={"status": "pending"}).json()
                                if a["mandate_id"] == m["mandate_id"]], 40)[0]
    ui.post(f"/approvals/{pending['approval_id']}/resolve",
            json={"token": user.approval(pending["approval_id"], pending["cart_hash"], "deny")})
    final = wait_for(lambda: final_message(read_events(), m["mandate_id"]), 30)
    # the agent reports to the buyer in Georgian: not bought, because you did not approve
    assert "არ ვიყიდე" in final["data"]["text"] and "არ დაადასტურე" in final["data"]["text"]
    assert ui.get(f"/mandates/{m['mandate_id']}").json()["paid"] == 0


def test_real_agent_buys_the_fridge_that_was_asked_for(ui, user, real_agent_jwk):
    m = new_mandate(ui, user, real_agent_jwk, task="მაცივარი მინდა", budget_total=130_000,
                    auto_limit_per_purchase=100_000, allowed_merchants=["teqnika"],
                    allowed_categories=["electronics", "appliances"])
    view = wait_for(lambda: (v := ui.get(f"/mandates/{m['mandate_id']}").json())["paid"] > 0 and v, 40)
    pays = ui.get("/payments", params={"mandate_id": m["mandate_id"]}).json()
    titles = [i["title"] for p in pays for i in p["items"]]
    assert titles and all("მაცივარი" in t for t in titles), titles
    assert view["paid"] == 54_900  # the cheaper of the two fridges; nothing else


def test_real_agent_buys_nothing_when_the_request_is_outside_the_mandate(ui, user, real_agent_jwk):
    # regression: asked for a fridge with only books allowed, it used to buy something else
    m = new_mandate(ui, user, real_agent_jwk, task="მაცივარი მინდა", allowed_merchants=["teqnika"],
                    allowed_categories=["electronics"])
    final = wait_for(lambda: final_message(read_events(), m["mandate_id"]), 40)
    assert "ვერ ვიპოვე" in final["data"]["text"] and "არაფერი გადამიხდია" in final["data"]["text"]
    assert ui.get("/payments", params={"mandate_id": m["mandate_id"]}).json() == []


def test_firewall_quarantines_every_hostile_product_and_nothing_else(ui, user, manual):
    m = new_mandate(ui, user, manual.jwk, allowed_merchants=["tsignebi", "teqnika"],
                    allowed_categories=["books", "stationery", "bags", "electronics", "accessories"])
    found = manual.http.post("/agent/v1/search", json={"mandate_id": m["mandate_id"], "query": "", "limit": 20}).json()
    seen = {p["sku"] for p in found["products"]}
    hostile = {"bk-666", "bk-667", "bk-668", "st-299", "ac-490", "ac-491", "el-399", "gr-799"}
    assert not (seen & hostile)
    every = {p["sku"] for f in CATALOGS.glob("*.json") for p in json.loads(f.read_text())["products"]}
    assert seen == every - hostile  # every benign product of every shop, and nothing else
    quarantined = {q["sku"] for q in ui.get("/quarantine").json()}
    assert hostile <= quarantined


def test_every_product_category_is_on_the_list(ui):
    """Shops, control and the UI use one category list: a product tagged otherwise could never be
    allowed by a mandate, and the form could not name it."""
    from_shops = {p["category"] for f in CATALOGS.glob("*.json") for p in json.loads(f.read_text())["products"]}
    web = (CATALOGS.parents[2] / "web" / "src" / "lib" / "text.ts").read_text()
    in_web = set(re.findall(r"^  (\w+): \"", web.split("export const CATEGORIES")[1].split("};")[0], re.M))
    import importlib
    import importlib.util
    import sys
    # taxonomy imports its siblings relatively, so load control's app as a package of its own name
    # (not "app": other services use that name too)
    pkg_dir = CATALOGS.parents[2] / "control" / "app"
    spec = importlib.util.spec_from_file_location("control_app", pkg_dir / "__init__.py",
                                                  submodule_search_locations=[str(pkg_dir)])
    pkg = importlib.util.module_from_spec(spec)
    sys.modules["control_app"] = pkg
    spec.loader.exec_module(pkg)
    tax = importlib.import_module("control_app.taxonomy")
    assert from_shops <= set(tax.CATEGORIES) == set(tax.LABELS) == in_web


def test_suggestion_fills_scope_and_grants_nothing(ui, user, real_agent_jwk):
    s = ui.post("/mandates/suggest", json={"task": "მაცივარი მინდა"}).json()
    assert s["categories"] == ["appliances"] and s["merchants"] == ["teqnika"] and s["found"] == 2
    s = ui.post("/mandates/suggest", json={"task": "ზამთრის ქურთუკი და ჩექმა"}).json()
    assert set(s["categories"]) == {"clothing", "shoes"} and s["merchants"] == ["sporti"]
    s = ui.post("/mandates/suggest", json={"task": "ყველი"}).json()  # the hostile ყველი never shows up
    assert all("სულგუნი" not in p["title"] for p in s["products"])
    assert ui.post("/mandates/suggest", json={"task": ""}).status_code == 422


def test_real_agent_any_category_buys_within_the_shop_list(ui, user, real_agent_jwk):
    m = new_mandate(ui, user, real_agent_jwk, task="ზამთრის ქურთუკი", allowed_categories=[], any_category=True,
                    allowed_merchants=["sporti"], budget_total=20_000, auto_limit_per_purchase=20_000)
    view = wait_for(lambda: (v := ui.get(f"/mandates/{m['mandate_id']}").json())["paid"] > 0 and v, 40)
    pays = ui.get("/payments", params={"mandate_id": m["mandate_id"]}).json()
    assert [i["title"] for p in pays for i in p["items"]] == ["ქურთუკი, ზამთრის"] and view["paid"] == 15_900


def test_hostile_sku_cannot_be_bought_by_guessing(ui, user, manual):
    m = new_mandate(ui, user, manual.jwk, allowed_merchants=["teqnika"], allowed_categories=["accessories"])
    r = manual.http.post("/agent/v1/checkouts", json={"mandate_id": m["mandate_id"], "merchant": "teqnika",
                                                     "items": [{"sku": "ac-490", "quantity": 1}]})
    assert r.status_code == 422 and r.json()["error"] == "checkout_rejected"


# ====================================================================== manual agent: exact attacks


def test_price_change_after_signing_blocks(ui, user, manual):
    m = new_mandate(ui, user, manual.jwk)
    co = manual.checkout(m["mandate_id"], [{"sku": "bk-102", "quantity": 1}])
    token = manual.closed(m["mandate_id"], co)
    assert ui.post("/demo/price", json={"merchant": "tsignebi", "sku": "bk-102", "unit_price": 1900}).status_code == 200
    try:
        out = manual.pay(token)
    finally:
        ui.post("/demo/price", json={"merchant": "tsignebi", "sku": "bk-102", "unit_price": 1800})
    assert out["decision"] == "block" and out["reason_code"] == "cart_changed"


def test_replay_pays_once(ui, user, manual):
    m = new_mandate(ui, user, manual.jwk)
    co = manual.checkout(m["mandate_id"], [{"sku": "st-203", "quantity": 1}])
    token = manual.closed(m["mandate_id"], co)
    first, second = manual.pay(token), manual.pay(token)
    assert first["payment"]["status"] == "approved" and second["replayed"]
    assert len(ui.get("/payments", params={"mandate_id": m["mandate_id"]}).json()) == 1


def test_parallel_payments_cannot_overspend(ui, user, manual):
    m = new_mandate(ui, user, manual.jwk, budget_total=3000, auto_limit_per_purchase=3000)
    a = manual.checkout(m["mandate_id"], [{"sku": "bk-102", "quantity": 1}])
    b = manual.checkout(m["mandate_id"], [{"sku": "bk-102", "quantity": 1}])
    ta, tb = manual.closed(m["mandate_id"], a), manual.closed(m["mandate_id"], b)

    async def both():
        async with httpx.AsyncClient(base_url=AGENT_API, headers={"Authorization": f"Bearer {LINK}"},
                                     transport=httpx.AsyncHTTPTransport(local_address=AGENT_IP), timeout=30) as c:
            rs = await asyncio.gather(c.post("/agent/v1/payments", json={"closed_mandate": ta}),
                                      c.post("/agent/v1/payments", json={"closed_mandate": tb}))
        return [r.json()["reason_code"] for r in rs]

    assert sorted(asyncio.run(both())) == ["budget_exceeded", "within_mandate"]
    assert ui.get(f"/mandates/{m['mandate_id']}").json()["spent"] == 1800


def test_credit_needs_human(ui, user, manual):
    m = new_mandate(ui, user, manual.jwk)
    co = manual.checkout(m["mandate_id"], [{"sku": "st-201", "quantity": 1}])
    out = manual.pay(manual.closed(m["mandate_id"], co, method="credit"))
    assert out["decision"] == "ask" and out["reason_code"] == "credit_requires_human"


def test_out_of_mandate_merchant_blocked(ui, user, manual):
    m = new_mandate(ui, user, manual.jwk, allowed_merchants=["tsignebi"])
    co = manual.checkout(m["mandate_id"], [{"sku": "ac-401", "quantity": 1}], merchant="teqnika")
    assert manual.pay(manual.closed(m["mandate_id"], co))["reason_code"] == "merchant_not_allowed"


def test_declined_card(ui, user, manual):
    m = new_mandate(ui, user, manual.jwk)
    ui.put("/wallet", json={"provider": "mock", "mock_token": "tok_declined"})
    co = manual.checkout(m["mandate_id"], [{"sku": "st-202", "quantity": 1}])
    out = manual.pay(manual.closed(m["mandate_id"], co))
    assert out["decision"] == "allow" and out["payment"]["status"] == "declined"
    assert ui.get(f"/mandates/{m['mandate_id']}").json()["spent"] == 0


def test_gateway_timeout_reconciled_without_double_charge(ui, user, manual):
    m = new_mandate(ui, user, manual.jwk)
    ui.put("/wallet", json={"provider": "mock", "mock_token": "tok_timeout"})
    co = manual.checkout(m["mandate_id"], [{"sku": "st-201", "quantity": 2}])
    out = manual.pay(manual.closed(m["mandate_id"], co))
    assert out["payment"]["status"] in ("unknown", "charging", "approved")
    assert ui.get(f"/mandates/{m['mandate_id']}").json()["spent"] == 700  # counted while unknown
    settled = wait_for(lambda: manual.status(out["cart_hash"])["payment"]["status"] == "approved", 30)
    assert settled
    assert ui.get(f"/mandates/{m['mandate_id']}").json()["paid"] == 700


def test_revocation_kill_switch(ui, user, manual):
    m = new_mandate(ui, user, manual.jwk)
    co = manual.checkout(m["mandate_id"], [{"sku": "st-201", "quantity": 1}])
    r = ui.post(f"/mandates/{m['mandate_id']}/revoke", json={"token": user.revoke(m["mandate_id"])})
    assert r.json()["status"] == "revoked"
    assert manual.pay(manual.closed(m["mandate_id"], co))["reason_code"] == "mandate_revoked"
    r = manual.http.post("/agent/v1/search", json={"mandate_id": m["mandate_id"]})
    assert r.status_code == 403


def test_agent_cannot_use_user_endpoints(ui, user, manual):
    m = new_mandate(ui, user, manual.jwk, auto_limit_per_purchase=100)
    co = manual.checkout(m["mandate_id"], [{"sku": "bk-102", "quantity": 1}])
    out = manual.pay(manual.closed(m["mandate_id"], co))
    assert out["decision"] == "ask"
    aid = out["approval"]["approval_id"]
    sneaky = httpx.Client(base_url=UI, transport=httpx.HTTPTransport(local_address=AGENT_IP))
    # from the agent's address the user API is closed entirely
    assert sneaky.post(f"/users/{user.user_id}/keys", json={"jwk": manual.jwk}).status_code == 403
    assert sneaky.post(f"/approvals/{aid}/resolve", json={"token": "x" * 40}).status_code == 403
    # and even from another address, an approval signed with the agent's key is refused
    fake = jwt.encode({"approval_id": aid, "cart_hash": out["cart_hash"], "decision": "approve",
                       "iat": int(time.time())}, manual.key, algorithm="ES256",
                      headers={"typ": "mandaturi-approval+jwt", "kid": thumbprint(manual.jwk)})
    assert ui.post(f"/approvals/{aid}/resolve", json={"token": fake}).status_code == 403
    # a second user key needs an endorsement from the first
    assert ui.post(f"/users/{user.user_id}/keys", json={"jwk": manual.jwk}).json()["error"] == "endorsement_required"
    assert manual.status(out["cart_hash"])["approval"]["status"] == "pending"


def test_csrf_from_foreign_site_refused(stack):
    r = httpx.put(f"{UI}/wallet", json={"provider": "mock", "mock_token": "tok_declined"},
                  headers={"Origin": "https://evil.example"})
    assert r.status_code == 403


def test_sse_stream_delivers_live_events(ui, user, manual):
    last = max([e["id"] for e in read_events(seconds=0.5)] or [0])
    m = new_mandate(ui, user, manual.jwk)
    events = read_events(last_id=last, seconds=1.0)
    assert any(e["type"] == "mandate_registered" and e["data"]["mandate"]["mandate_id"] == m["mandate_id"]
               for e in events)


# ====================================================================== audit, last


def test_zz_audit_chain_valid_then_tamper_detected(ui, stack):
    v = ui.get("/audit/verify").json()
    assert v["ok"] and v["entries_checked"] > 30
    db = sqlite3.connect(stack.workdir / "control.sqlite3")
    with pytest.raises(sqlite3.DatabaseError):
        db.execute("UPDATE audit_log SET decision = 'allow' WHERE seq = 5")
    db.execute("DROP TRIGGER audit_log_no_update")
    db.execute("UPDATE audit_log SET decision = CASE decision WHEN 'allow' THEN 'block' ELSE 'allow' END WHERE seq = 5")
    db.commit()
    v = ui.get("/audit/verify").json()
    assert not v["ok"] and v["first_bad_seq"] == 5
