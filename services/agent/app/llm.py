"""Model providers behind one small interface.

    anthropic  Claude via the Messages API (tool use)
    openai     any OpenAI-compatible /chat/completions endpoint (OpenAI, local servers, ...)
    scripted   a deterministic rule-based shopper: no API key needed; used for demos and e2e

Conversation is kept in a provider-neutral form:
    {"role": "user", "text": ...}
    {"role": "assistant", "text": ..., "tool_calls": [ToolCall, ...]}
    {"role": "tool", "tool_call_id": ..., "name": ..., "content": "<json>"}
"""

from __future__ import annotations

import json
import re
from collections.abc import Generator
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    args: dict[str, Any]


@dataclass
class Turn:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)


class Provider(Protocol):
    name: str

    async def step(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> Turn: ...


class LLMError(Exception):
    pass


# ====================================================================== Anthropic


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, api_key: str, model: str, base_url: str = "https://api.anthropic.com",
                 transport: httpx.AsyncBaseTransport | None = None, max_tokens: int = 1500) -> None:
        self.api_key, self.model, self.base_url, self.max_tokens = api_key, model, base_url.rstrip("/"), max_tokens
        self.transport = transport

    @staticmethod
    def convert(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for m in messages:
            if m["role"] == "user":
                out.append({"role": "user", "content": m["text"]})
            elif m["role"] == "assistant":
                blocks: list[dict[str, Any]] = []
                if m.get("text"):
                    blocks.append({"type": "text", "text": m["text"]})
                for tc in m.get("tool_calls", []):
                    blocks.append({"type": "tool_use", "id": tc.id, "name": tc.name, "input": tc.args})
                out.append({"role": "assistant", "content": blocks or [{"type": "text", "text": "…"}]})
            elif m["role"] == "tool":
                block = {"type": "tool_result", "tool_use_id": m["tool_call_id"], "content": m["content"]}
                if out and out[-1]["role"] == "user" and isinstance(out[-1]["content"], list):
                    out[-1]["content"].append(block)
                else:
                    out.append({"role": "user", "content": [block]})
        return out

    async def step(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> Turn:
        body = {
            "model": self.model, "max_tokens": self.max_tokens, "system": system,
            "tools": [{"name": t["name"], "description": t["description"], "input_schema": t["schema"]} for t in tools],
            "messages": self.convert(messages),
        }
        async with httpx.AsyncClient(timeout=120, transport=self.transport) as c:
            r = await c.post(f"{self.base_url}/v1/messages", json=body, headers={
                "x-api-key": self.api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
        if r.status_code != 200:
            raise LLMError(f"anthropic {r.status_code}: {r.text[:300]}")
        data = r.json()
        turn = Turn()
        for block in data.get("content", []):
            if block.get("type") == "text":
                turn.text += block.get("text", "")
            elif block.get("type") == "tool_use":
                turn.tool_calls.append(ToolCall(block["id"], block["name"], block.get("input") or {}))
        return turn


# ====================================================================== OpenAI-compatible


class OpenAIProvider:
    name = "openai"

    def __init__(self, api_key: str, model: str, base_url: str = "https://api.openai.com/v1",
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.api_key, self.model, self.base_url = api_key, model, base_url.rstrip("/")
        self.transport = transport

    @staticmethod
    def convert(system: str, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = [{"role": "system", "content": system}]
        for m in messages:
            if m["role"] == "user":
                out.append({"role": "user", "content": m["text"]})
            elif m["role"] == "assistant":
                msg: dict[str, Any] = {"role": "assistant", "content": m.get("text") or None}
                if m.get("tool_calls"):
                    msg["tool_calls"] = [{"id": tc.id, "type": "function", "function": {
                        "name": tc.name, "arguments": json.dumps(tc.args, ensure_ascii=False)}} for tc in m["tool_calls"]]
                out.append(msg)
            elif m["role"] == "tool":
                out.append({"role": "tool", "tool_call_id": m["tool_call_id"], "content": m["content"]})
        return out

    async def step(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> Turn:
        body = {
            "model": self.model,
            "messages": self.convert(system, messages),
            "tools": [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                         "parameters": t["schema"]}} for t in tools],
        }
        async with httpx.AsyncClient(timeout=120, transport=self.transport) as c:
            r = await c.post(f"{self.base_url}/chat/completions", json=body,
                             headers={"Authorization": f"Bearer {self.api_key}"})
        if r.status_code != 200:
            raise LLMError(f"openai {r.status_code}: {r.text[:300]}")
        msg = r.json()["choices"][0]["message"]
        turn = Turn(text=msg.get("content") or "")
        for tc in msg.get("tool_calls") or []:
            try:
                args = json.loads(tc["function"].get("arguments") or "{}")
            except ValueError:
                args = {}
            turn.tool_calls.append(ToolCall(tc["id"], tc["function"]["name"], args if isinstance(args, dict) else {}))
        return turn


# ====================================================================== scripted


def _stems(text: str) -> set[str]:
    return {w[:5].casefold() for w in re.findall(r"\w{4,}", text)}


def shopper_plan(claims: dict[str, Any]) -> Generator[ToolCall, dict[str, Any], None]:
    """A deterministic shopper: per allowed category, pick the in-stock product that best
    matches the task words (cheapest on ties), one checkout per merchant, then pay."""
    n = 0

    def call(name: str, **args: Any) -> ToolCall:
        nonlocal n
        n += 1
        return ToolCall(f"s{n}", name, args)

    task = str(claims.get("task", ""))
    task_stems = _stems(task)
    merchants = set(claims.get("allowed_merchants", []))
    wants_credit = "განვადებ" in task and "credit" in claims.get("allowed_payment_methods", [])
    yield call("message_user", text=f"ვიწყებ დავალებას: {task}")

    picks: dict[str, dict[str, Any]] = {}
    for category in claims.get("allowed_categories", []):
        res = yield call("search_products", category=category)
        products = [p for p in res.get("products", []) if p.get("merchant") in merchants and p.get("stock", 0) > 0]
        if not products:
            continue
        best = min(products, key=lambda p: (-len(_stems(p["title"] + " " + p.get("description", "")) & task_stems),
                                            p["unit_price"]))
        picks[best["sku"]] = best

    by_merchant: dict[str, list[dict[str, Any]]] = {}
    for p in picks.values():
        by_merchant.setdefault(p["merchant"], []).append(p)
    if not by_merchant:
        yield call("finish", summary="მანდატის ფარგლებში შესაფერისი პროდუქტი ვერ ვიპოვე.")
        return

    report: list[str] = []
    for merchant, products in sorted(by_merchant.items()):
        res = yield call("create_checkout", merchant=merchant,
                         items=[{"sku": p["sku"], "quantity": 1} for p in products])
        co = res.get("checkout")
        if not co:
            report.append(f"{merchant}: კალათა ვერ შეიქმნა ({res.get('error')}).")
            continue
        names = ", ".join(line["title"] for line in co["lines"])
        res = yield call("pay", checkout_id=co["checkout_id"], payment_method="credit" if wants_credit else "card")
        if res.get("decision") == "ask" and res.get("cart_hash"):
            yield call("message_user", text=f"{names}: საჭიროა თქვენი დასტური — {res.get('reason_text', '')}")
            res = yield call("wait_for_payment", cart_hash=res["cart_hash"])
        payment = res.get("payment") or {}
        approval = res.get("approval") or {}
        if payment.get("status") == "approved":
            report.append(f"✓ {names} — გადახდილია ({payment.get('amount_text', '')}).")
        elif res.get("decision") == "block":
            report.append(f"✗ {names} — დაიბლოკა: {res.get('reason_text', '')}")
        elif approval.get("status") in ("denied", "expired", "failed"):
            report.append(f"✗ {names} — არ შესრულდა (დასტური: {approval.get('status')}).")
        elif payment.get("status") == "declined":
            report.append(f"✗ {names} — ბანკმა უარყო.")
        else:
            report.append(f"… {names} — სტატუსი: {payment.get('status') or res.get('error') or res.get('decision')}.")
    yield call("finish", summary="\n".join(report))


class ScriptedProvider:
    name = "scripted"

    def __init__(self, claims: dict[str, Any]) -> None:
        self._plan = shopper_plan(claims)
        self._started = False

    async def step(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> Turn:
        try:
            if not self._started:
                self._started = True
                tc = next(self._plan)
            else:
                last = messages[-1]
                result = json.loads(last["content"]) if last.get("role") == "tool" else {}
                tc = self._plan.send(result)
        except StopIteration:
            return Turn()
        return Turn(tool_calls=[tc])
