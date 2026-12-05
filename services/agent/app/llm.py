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
from collections.abc import Generator
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from .matching import parts, pick, words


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


# What a payment or approval status means, for the shopper's report to the user.
_APPROVAL_KA = {"denied": "არ დაადასტურე", "expired": "დასტურის ვადა გავიდა",
                "failed": "დასტურის შემდეგ შემოწმება ვერ გაიარა"}
_SETTLING = ("charging", "unknown")


def _gel(tetri: int) -> str:
    return f"{tetri // 100},{tetri % 100:02d} ₾"


def _outcome(names: str, res: dict[str, Any]) -> str:
    """One line of the report for one cart, from control's answer."""
    payment = res.get("payment") or {}
    approval = res.get("approval") or {}
    if payment.get("status") == "approved":
        return f"✓ {names} — გადახდილია ({payment.get('amount_text', '')})."
    if res.get("decision") == "block":
        return f"✗ {names} — დაიბლოკა: {res.get('reason_text', '')}"
    if approval.get("status") in _APPROVAL_KA:
        return f"✗ {names} — არ ვიყიდე: {_APPROVAL_KA[approval['status']]}."
    if payment.get("status") == "declined" and payment.get("detail") == "expired":
        return f"✗ {names} — ბანკმა არ უპასუხა და გადახდას ვადა გაუვიდა. თანხა არ ჩამოჭრილა."
    if payment.get("status") == "declined":
        return f"✗ {names} — ბანკმა უარყო."
    if payment.get("status") in _SETTLING:
        return f"… {names} — ბანკის პასუხს ჯერ ველოდები; თანხა დარეზერვებულია."
    if approval.get("status") == "pending":
        return f"… {names} — შენს დასტურს ელოდება."
    if res.get("error"):
        return f"✗ {names} — ვერ ვიყიდე ({res.get('message') or res['error']})."
    return f"✗ {names} — ვერ ვიყიდე."


WATCH_ROUNDS = 36  # how many waits one run makes while watching a price ...
WATCH_SECONDS = 600  # ... of this long each (6 hours in all)


def _buy_exact_items(claims: dict[str, Any], call: Any) -> Generator[ToolCall, dict[str, Any], None]:
    """The user chose the exact items and signed for them: buy those, nothing else.
    With wait_for_price, first wait until each is at or under the price the user set."""
    items = list(claims["items"])
    report: list[str] = []
    if claims.get("wait_for_price"):
        ready = []
        for it in items:
            res = yield call("wait_for_price", merchant=it["merchant"], sku=it["sku"],
                             max_unit_price=it["max_unit_price"], max_seconds=1)
            now = (res.get("product") or {}).get("unit_price")
            if not res.get("reached") and now is not None:
                yield call("message_user", text=f"„{it['title']}“ ახლა {_gel(now)} ღირს. ვაკვირდები და ვიყიდი, "
                                                f"როცა {_gel(it['max_unit_price'])} ან ნაკლები გახდება.")
            rounds = 0
            while not res.get("reached") and not res.get("error") and rounds < WATCH_ROUNDS:
                rounds += 1
                res = yield call("wait_for_price", merchant=it["merchant"], sku=it["sku"],
                                 max_unit_price=it["max_unit_price"], max_seconds=WATCH_SECONDS)
            if res.get("reached"):
                ready.append(it)
            elif res.get("error"):
                report.append(f"✗ {it['title']} — ფასს ვეღარ ვაკვირდები ({res.get('message') or res['error']}).")
            else:
                report.append(f"… {it['title']} — ფასი ჯერ არ ჩამოსულა {_gel(it['max_unit_price'])}-მდე. არაფერი გადამიხდია.")
        items = ready
    by_merchant: dict[str, list[dict[str, Any]]] = {}
    for it in items:
        by_merchant.setdefault(it["merchant"], []).append(it)
    for merchant, wanted in sorted(by_merchant.items()):
        names = ", ".join(it["title"] for it in wanted)
        res = yield call("create_checkout", merchant=merchant, items=[
            {"sku": it["sku"], "quantity": it.get("quantity", 1), "options": it.get("options") or {}} for it in wanted])
        co = res.get("checkout")
        if not co:
            report.append(f"✗ {names} — კალათა ვერ შეიქმნა ({res.get('message') or res.get('error')}).")
            continue
        res = yield call("pay", checkout_id=co["checkout_id"], payment_method="card")
        waiting = res.get("decision") == "ask" or (res.get("payment") or {}).get("status") in _SETTLING
        if waiting and res.get("cart_hash"):
            res = yield call("wait_for_payment", cart_hash=res["cart_hash"])
        report.append(_outcome(names, res))
    yield call("finish", summary="\n".join(report) or "არაფერი გადამიხდია.")


def shopper_plan(claims: dict[str, Any]) -> Generator[ToolCall, dict[str, Any], None]:
    """A deterministic shopper for running without a model.

    It buys only what the request names, one product per part of the request ("X და Y" is two
    parts), using the rules in matching.py. If a part is not clear enough to choose a product
    it buys nothing for it and says what it found. (A real model does this better; this
    exists so the demo works offline and is predictable.)
    """
    n = 0

    def call(name: str, **args: Any) -> ToolCall:
        nonlocal n
        n += 1
        return ToolCall(f"s{n}", name, args)

    task = str(claims.get("task", ""))
    if claims.get("items"):
        yield from _buy_exact_items(claims, call)
        return
    merchants = set(claims.get("allowed_merchants", []))
    categories = set(claims.get("allowed_categories", []))
    any_category = claims.get("any_category") is True
    wants_credit = "განვადებ" in task and "credit" in claims.get("allowed_payment_methods", [])

    # 1. look through the mandate's categories, then search for every word of the request.
    #    Everything it sees has passed the firewall.
    seen: dict[tuple[str, str], dict[str, Any]] = {}
    for category in claims.get("allowed_categories", []):
        res = yield call("search_products", category=category)
        seen.update({(p.get("merchant"), p.get("sku")): p for p in res.get("products", [])})
    for word in words(task):
        res = yield call("search_products", query=word)
        seen.update({(p.get("merchant"), p.get("sku")): p for p in res.get("products", [])})
    in_scope = [p for p in seen.values()
                if p.get("merchant") in merchants and (any_category or p.get("category") in categories)]
    elsewhere = [p for p in seen.values() if p not in in_scope]

    # 2. one product per part of the request; note the parts that found nothing to buy
    picks: dict[str, dict[str, Any]] = {}
    notes: list[str] = []
    for part in parts(task):
        found = pick(part, in_scope)
        if found.best and found.best.get("variants"):
            names = ", ".join(v["name"] for v in found.best["variants"])
            notes.append(f"„{found.best['title']}“ — {names} უნდა ვიცოდე. შეუკვეთე თავიდან და აირჩიე.")
            continue
        if found.best:
            picks[found.best["sku"]] = found.best
            continue
        if found.ambiguous:
            names = ", ".join(p["title"] for p in found.candidates[:4])
            notes.append(f"„{part}“ — რომელი, ვერ გავიგე. არის: {names}. დააზუსტე და ახალი მანდატით ვიყიდი.")
            continue
        outside = pick(part, elsewhere)
        if outside.best or outside.candidates:
            names = ", ".join(sorted({p["title"] for p in outside.candidates[:4]}))
            notes.append(f"„{part}“ — მანდატის მაღაზიებსა და კატეგორიებში ვერ ვიპოვე. სხვაგან არის: {names}. "
                         "თუ გინდა, მანდატს ეს კატეგორია ან მაღაზია დაამატე.")
        else:
            notes.append(f"„{part}“ — ვერცერთ მაღაზიაში ვერ ვიპოვე.")

    if not picks:
        yield call("finish", summary="\n".join(notes or [f"„{task}“ — ვერცერთ მაღაზიაში ვერ ვიპოვე."])
                   + "\nარაფერი გადამიხდია.")
        return

    by_merchant: dict[str, list[dict[str, Any]]] = {}
    for p in picks.values():
        by_merchant.setdefault(p["merchant"], []).append(p)

    report: list[str] = []
    for merchant, products in sorted(by_merchant.items()):
        res = yield call("create_checkout", merchant=merchant,
                         items=[{"sku": p["sku"], "quantity": 1} for p in products])
        co = res.get("checkout")
        if not co:
            report.append(f"✗ {', '.join(p['title'] for p in products)} — კალათა ვერ შეიქმნა.")
            continue
        names = ", ".join(line["title"] for line in co["lines"])
        res = yield call("pay", checkout_id=co["checkout_id"], payment_method="credit" if wants_credit else "card")
        waiting = res.get("decision") == "ask" or (res.get("payment") or {}).get("status") in _SETTLING
        if waiting and res.get("cart_hash"):
            res = yield call("wait_for_payment", cart_hash=res["cart_hash"])
        report.append(_outcome(names, res))
    yield call("finish", summary="\n".join(report + notes))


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
