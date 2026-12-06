"""Agent against a fake control API: signing, tools, the loop with fake LLM servers."""

from __future__ import annotations

import json
from typing import Any

import httpx
import jwt
import pytest
from jwt.algorithms import ECAlgorithm

from app.llm import AnthropicProvider, OpenAIProvider, ScriptedProvider
from app.runner import run_agent
from app.signing import cart_hash, load_or_create_key, public_jwk
from app.tools import ControlClient

CLAIMS = {
    "mandate_id": "m-1", "user_id": "u", "task": "სასკოლო წიგნები და რვეული", "currency": "GEL",
    "budget_total": 20000, "auto_limit_per_purchase": 5000, "allowed_categories": ["books", "stationery"],
    "allowed_merchants": ["tsignebi"], "allowed_payment_methods": ["card"], "credit_requires_human": True,
    "nbf": 0, "exp": 9_999_999_999, "cnf": {"jwk": {}},
}
PRODUCTS = [
    {"merchant": "tsignebi", "sku": "bk-1", "title": "ქართული ენის წიგნი", "description": "", "category": "books",
     "unit_price": 2200, "currency": "GEL", "stock": 5},
    {"merchant": "tsignebi", "sku": "bk-2", "title": "ენციკლოპედია", "description": "", "category": "books",
     "unit_price": 8900, "currency": "GEL", "stock": 5},
    {"merchant": "tsignebi", "sku": "st-1", "title": "რვეული", "description": "", "category": "stationery",
     "unit_price": 350, "currency": "GEL", "stock": 5},
    {"merchant": "teqnika", "sku": "el-1", "title": "ყურსასმენი", "description": "", "category": "books",
     "unit_price": 100, "currency": "GEL", "stock": 5},
]


class FakeControl:
    def __init__(self, ask_over: int = 5000) -> None:
        self.ask_over = ask_over
        self.paid: list[dict] = []
        self.messages: list[dict] = []
        self.checkouts: dict[str, dict] = {}
        self.polls = 0

    def handler(self, r: httpx.Request) -> httpx.Response:
        assert r.headers["authorization"] == "Bearer t"
        path = r.url.path
        body = json.loads(r.content) if r.content else {}
        if path == "/agent/v1/mandates/m-1":
            return httpx.Response(200, json={"mandate_id": "m-1", "status": "active", "claims": CLAIMS, "spent": 0})
        if path == "/agent/v1/search":
            q = (body.get("query") or "").casefold()
            items = [p for p in PRODUCTS if (not body.get("category") or p["category"] == body["category"])
                     and q in (p["title"] + " " + p["description"]).casefold()]
            return httpx.Response(200, json={"products": items})
        if path == "/agent/v1/checkouts":
            lines = []
            for it in body["items"]:
                p = next(p for p in PRODUCTS if p["sku"] == it["sku"])
                lines.append({"sku": p["sku"], "title": p["title"], "category": p["category"],
                              "quantity": it["quantity"], "unit_price": p["unit_price"]})
            co = {"checkout_id": f"co-{len(self.checkouts) + 1}", "merchant": body["merchant"], "currency": "GEL",
                  "lines": lines, "total": sum(line["unit_price"] * line["quantity"] for line in lines)}
            self.checkouts[co["checkout_id"]] = co
            return httpx.Response(200, json={"checkout": co})
        if path == "/agent/v1/payments":
            token = body["closed_mandate"]
            claims = jwt.decode(token, options={"verify_signature": False})
            self.paid.append({"token": token, "claims": claims})
            co = self.checkouts[claims["checkout_id"]]
            assert claims["cart_hash"] == cart_hash(co)
            if co["total"] > self.ask_over:
                return httpx.Response(200, json={"cart_hash": claims["cart_hash"], "decision": "ask",
                                                 "reason_text": "საჭიროა დასტური",
                                                 "approval": {"approval_id": "a1", "status": "pending"}, "payment": None})
            return httpx.Response(200, json={"cart_hash": claims["cart_hash"], "decision": "allow",
                                             "payment": {"status": "approved", "amount_text": "x"}})
        if path.startswith("/agent/v1/payments/"):
            self.polls += 1
            done = self.polls >= 2
            return httpx.Response(200, json={
                "cart_hash": path.rsplit("/", 1)[1], "decision": "ask",
                "approval": {"status": "approved" if done else "pending"},
                "payment": {"status": "approved", "amount_text": "y"} if done else None})
        if path == "/agent/v1/messages":
            self.messages.append(body)
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(404, json={"error": "nf"})

    def client(self) -> ControlClient:
        return ControlClient("http://control:8100", "t", transport=httpx.MockTransport(self.handler))


@pytest.fixture
def key():
    return load_or_create_key(None)


async def test_scripted_run_signs_and_waits(key):
    fc = FakeControl(ask_over=2000)
    state = await run_agent("m-1", fc.client(), key, ScriptedProvider, poll_interval=0)
    assert state.finished
    # one checkout at the allowed merchant only (teqnika product ignored), with book + notebook
    assert len(fc.paid) == 1
    claims = fc.paid[0]["claims"]
    assert claims["merchant"] == "tsignebi" and claims["total"] == 2200 + 350
    # the signature verifies with the agent's public key
    pub = ECAlgorithm.from_jwk(json.dumps(public_jwk(key)))
    jwt.decode(fc.paid[0]["token"], pub, algorithms=["ES256"])
    assert jwt.get_unverified_header(fc.paid[0]["token"])["typ"] == "mandaturi-closed+jwt"
    assert fc.polls >= 2  # waited for the approval
    assert fc.messages[-1]["final"] and "გადახდილია" in fc.messages[-1]["text"]


async def test_pay_refuses_unknown_checkout(key):
    from app.tools import RunState, Tools
    fc = FakeControl()
    tools = Tools(fc.client(), key, RunState("m-1", CLAIMS))
    out = await tools.call("pay", {"checkout_id": "co-invented"})
    assert "error" in out and not fc.paid


async def test_unknown_tool_and_bad_args(key):
    from app.tools import RunState, Tools
    tools = Tools(FakeControl().client(), key, RunState("m-1", CLAIMS))
    assert "error" in await tools.call("transfer_money", {"to": "x"})
    assert "error" in await tools.call("pay", {"nope": 1})
    assert "error" in await tools.call("create_checkout", {"merchant": "tsignebi", "items": [{"sku": "x", "quantity": "many"}]})
    assert "error" in await tools.call("search_products", "not a dict")  # type: ignore[arg-type]


def anthropic_server(script: list[dict]):
    seen: list[dict] = []

    def handler(r: httpx.Request) -> httpx.Response:
        body = json.loads(r.content)
        seen.append(body)
        assert r.headers["x-api-key"] == "k"
        return httpx.Response(200, json=script[len(seen) - 1])

    return httpx.MockTransport(handler), seen


async def test_anthropic_loop(key):
    transport, seen = anthropic_server([
        {"content": [{"type": "text", "text": "ვეძებ"},
                     {"type": "tool_use", "id": "t1", "name": "search_products", "input": {"category": "stationery"}}]},
        {"content": [{"type": "tool_use", "id": "t2", "name": "create_checkout",
                      "input": {"merchant": "tsignebi", "items": [{"sku": "st-1", "quantity": 2}]}}]},
        {"content": [{"type": "tool_use", "id": "t3", "name": "pay", "input": {"checkout_id": "co-1"}}]},
        {"content": [{"type": "text", "text": "ორი რვეული ვიყიდე."}]},
    ])
    fc = FakeControl()
    state = await run_agent("m-1", fc.client(), key,
                            lambda c: AnthropicProvider("k", "claude-x", transport=transport), poll_interval=0)
    assert state.finished and state.summary == "ორი რვეული ვიყიდე."
    assert fc.paid[0]["claims"]["total"] == 700
    # tool results go back as tool_result blocks, and the shop data is marked untrusted
    second = seen[1]["messages"]
    assert second[-1]["content"][0]["type"] == "tool_result"
    assert "untrusted" in second[-1]["content"][0]["content"]
    assert "UNTRUSTED" in seen[0]["system"]


async def test_openai_loop(key):
    script = [
        {"choices": [{"message": {"content": None, "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "search_products", "arguments": "{}"}}]}}]},
        {"choices": [{"message": {"content": "მზადაა", "tool_calls": None}}]},
    ]
    seen: list[dict] = []

    def handler(r: httpx.Request) -> httpx.Response:
        seen.append(json.loads(r.content))
        return httpx.Response(200, json=script[len(seen) - 1])

    fc = FakeControl()
    state = await run_agent("m-1", fc.client(), key,
                            lambda c: OpenAIProvider("k", "m", transport=httpx.MockTransport(handler)))
    assert state.summary == "მზადაა"
    assert seen[1]["messages"][-1]["role"] == "tool"


async def test_model_cannot_sign_arbitrary_payload(key):
    """Even a fully hijacked model can only pick a checkout it created and a method;
    the signed total and cart hash always come from that checkout."""
    transport, _ = anthropic_server([
        {"content": [{"type": "tool_use", "id": "t1", "name": "create_checkout",
                      "input": {"merchant": "tsignebi", "items": [{"sku": "bk-2", "quantity": 1}]}}]},
        {"content": [{"type": "tool_use", "id": "t2", "name": "pay",
                      "input": {"checkout_id": "co-1", "total": 1, "cart_hash": "sha256:" + "0" * 64}}]},
        {"content": [{"type": "text", "text": "done"}]},
    ])
    fc = FakeControl()
    await run_agent("m-1", fc.client(), key, lambda c: AnthropicProvider("k", "m", transport=transport))
    assert fc.paid == []  # extra arguments are refused, nothing was signed


async def test_model_failure_is_reported(key):
    transport = httpx.MockTransport(lambda r: httpx.Response(529, text="overloaded"))
    fc = FakeControl()
    state = await run_agent("m-1", fc.client(), key, lambda c: AnthropicProvider("k", "m", transport=transport))
    assert state.finished and "მოდელ" in state.summary


async def test_runs_endpoint_requires_token(tmp_path):
    from app.main import build_app
    app = build_app({"AGENT_LINK_TOKEN": "t", "AGENT_KEY_PATH": str(tmp_path / "k.pem")},
                    control=FakeControl().client())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://agent") as c:
        assert (await c.get("/health")).status_code == 200
        assert (await c.post("/runs", json={"mandate_id": "m-1"})).status_code == 401
        r = await c.post("/runs", json={"mandate_id": "m-1"}, headers={"authorization": "Bearer t"})
        assert r.status_code == 202
    assert (tmp_path / "k.pem").stat().st_mode & 0o777 == 0o600


def test_key_persists(tmp_path):
    p = str(tmp_path / "k.pem")
    assert public_jwk(load_or_create_key(p)) == public_jwk(load_or_create_key(p))



def claims_with(**kw):
    return CLAIMS | kw


async def run_scripted(key, claims):
    fc = FakeControl()

    def handler(r):
        if r.url.path == "/agent/v1/mandates/m-1":
            return httpx.Response(200, json={"mandate_id": "m-1", "status": "active", "claims": claims, "spent": 0})
        return fc.handler(r)

    client = ControlClient("http://control:8100", "t", transport=httpx.MockTransport(handler))
    state = await run_agent("m-1", client, key, ScriptedProvider, poll_interval=0)
    return fc, state


async def test_scripted_buys_nothing_when_nothing_matches(key):
    """Regression: asked for a fridge, it bought a calculator. It must buy nothing."""
    fc, state = await run_scripted(key, claims_with(task="მაცივარი მინდა", allowed_categories=["books", "electronics"]))
    assert fc.paid == [] and fc.checkouts == {}
    assert "ვერ ვიპოვე" in state.summary and "არაფერი გადამიხდია" in state.summary


async def test_scripted_explains_a_match_outside_the_mandate(key):
    # the headphones exist, but only at teqnika, which this mandate does not allow
    fc, state = await run_scripted(key, claims_with(task="ყურსასმენი"))
    assert fc.paid == []
    assert "ყურსასმენი" in state.summary and "მანდატს" in state.summary


async def test_scripted_buys_only_what_the_task_names(key):
    fc, _ = await run_scripted(key, claims_with(task="რვეული მინდა", auto_limit_per_purchase=5000))
    assert len(fc.paid) == 1
    co = fc.checkouts[fc.paid[0]["claims"]["checkout_id"]]
    assert [line["title"] for line in co["lines"]] == ["რვეული"]


async def test_scripted_any_category_still_keeps_to_the_shop_list(key):
    fc, _ = await run_scripted(key, claims_with(task="ყურსასმენი", allowed_categories=[], any_category=True,
                                                allowed_merchants=["teqnika"]))
    co = fc.checkouts[fc.paid[0]["claims"]["checkout_id"]]
    assert [line["title"] for line in co["lines"]] == ["ყურსასმენი"]
    fc, state = await run_scripted(key, claims_with(task="ყურსასმენი", allowed_categories=[], any_category=True,
                                                    allowed_merchants=["tsignebi"]))
    assert fc.paid == [] and "მანდატს" in state.summary


# ---------------------------------------------------------------- exact items (the buyer chose from a shortlist)


ITEM = {"merchant": "tsignebi", "sku": "st-1", "title": "რვეული", "options": {}, "quantity": 1, "max_unit_price": 350}


async def test_scripted_buys_exactly_the_chosen_items(key):
    fc, state = await run_scripted(key, claims_with(task="რაც გინდა", items=[ITEM]))
    assert len(fc.paid) == 1 and fc.paid[0]["claims"]["total"] == 350
    assert "გადახდილია" in state.summary
    assert not [e for e in state.log if e["tool"] == "search_products"]  # nothing to look for: it was chosen


async def test_scripted_waits_for_the_price_and_does_not_pay_above_it(key, monkeypatch):
    import app.llm as llm

    monkeypatch.setattr(llm, "WATCH_ROUNDS", 1)
    monkeypatch.setattr(llm, "WATCH_SECONDS", 1)
    claims = claims_with(items=[ITEM | {"max_unit_price": 300}], wait_for_price=True)
    fc = FakeControl()

    def handler(r):
        if r.url.path == "/agent/v1/mandates/m-1":
            return httpx.Response(200, json={"mandate_id": "m-1", "status": "active", "claims": claims, "spent": 0})
        if r.url.path == "/agent/v1/product":
            return httpx.Response(200, json={"product": PRODUCTS[2]})  # still 350
        return fc.handler(r)

    client = ControlClient("http://control:8100", "t", transport=httpx.MockTransport(handler))
    state = await run_agent("m-1", client, key, ScriptedProvider, poll_interval=0)
    assert fc.paid == [] and "არაფერი გადამიხდია" in state.summary
    assert any("ვაკვირდები" in m["text"] for m in fc.messages)


# ---------------------------------------------------------------- the MCP server (a user's own Claude as the agent)


async def test_mcp_server_offers_the_agent_tools_and_signs_only_carts_control_returned(key, tmp_path):
    from app.mcp_server import build_server
    from app.signing import jwk_kid

    seen: list[tuple[str, dict]] = []
    fc = FakeControl()

    def handler(r: httpx.Request) -> httpx.Response:
        body = json.loads(r.content) if r.content else {}
        seen.append((r.url.path, body))
        if r.url.path == "/agent/v1/register":
            return httpx.Response(200, json={"kid": jwk_kid(body["jwk"])})
        if r.url.path == "/agent/v1/permission-requests":
            return httpx.Response(200, json={"request_id": "pr-1", "status": "pending"})
        if r.url.path == "/agent/v1/activity":
            return httpx.Response(200, json={"entry": {"id": 1}})
        if r.url.path == "/agent/v1/lookup":
            return httpx.Response(200, json={"product": {"sku": "r-1"}})
        return fc.handler(r)

    client = ControlClient("http://control:8100", "t", transport=httpx.MockTransport(handler))
    server = build_server({"MCP_AGENT_KEY_PATH": str(tmp_path / "k.pem")}, control=client)
    names = {t.name for t in await server.list_tools()}
    assert names == {"search_products", "lookup_product", "get_product", "request_purchase_permission", "request_open_permission",
                     "check_permission", "create_checkout", "pay", "wait_for_payment", "post_update", "report_search",
                     "list_shops"}

    async def call(tool, **args):
        out = await server.call_tool(tool, args)
        return out.structured_content if hasattr(out, "structured_content") else out

    asked = await call("request_purchase_permission", task="რვეული", items=[{"merchant": "tsignebi", "sku": "st-1"}])
    assert asked["approve_at"].endswith("/#/request/pr-1")
    assert seen[0][0] == "/agent/v1/register"  # registers itself before the first call
    assert seen[1][1]["agent_kid"] == jwk_kid(seen[0][1]["jwk"])
    assert "error" in await call("pay", mandate_id="m-1", checkout_id="made-up")  # only its own carts
    await call("create_checkout", mandate_id="m-1", merchant="tsignebi", items=[{"sku": "st-1"}])
    assert "merchant" not in seen[-1][1]["items"][0]  # control's checkout takes sku, quantity, options only
    paid = await call("pay", mandate_id="m-1", checkout_id="co-1")
    assert paid["decision"] == "allow" and fc.paid[0]["claims"]["checkout_id"] == "co-1"

    # what the user watches: every lookup, reported search and note carries this assistant's key
    kid = jwk_kid(seen[0][1]["jwk"])
    await call("report_search", query="site:zoommer.ge iphone", shops=["zoommer.ge"], found="2 under 1,700 ₾")
    assert seen[-1] == ("/agent/v1/activity", {"agent_kid": kid, "kind": "web_search", "query": "site:zoommer.ge iphone",
                                               "shops": ["zoommer.ge"], "note": "2 under 1,700 ₾"})
    await call("lookup_product", url="https://zoommer.ge/en/x-p1")
    assert seen[-1] == ("/agent/v1/lookup", {"url": "https://zoommer.ge/en/x-p1", "agent_kid": kid})
    assert (await call("post_update", text="out of stock at ee.ge"))["ok"]
    assert seen[-1] == ("/agent/v1/activity", {"agent_kid": kid, "kind": "note", "text": "out of stock at ee.ge"})
    await call("search_products", query="რვეული")  # test shops: what came back is shown to the user too
    assert seen[-1] == ("/agent/v1/search", {"query": "რვეული", "limit": 20, "agent_kid": kid})
    await call("get_product", merchant="tsignebi", sku="st-1")
    assert seen[-1] == ("/agent/v1/product", {"merchant": "tsignebi", "sku": "st-1", "agent_kid": kid})
    await call("list_shops")  # a new task: the bank app starts a fresh search
    assert ("/agent/v1/activity", {"agent_kid": kid, "kind": "start"}) in seen[-2:]
