"""Agent service. Receives "run mandate X" from control, shops through control's agent API.

It holds no payment keys and has no route to shops or payments (Compose network).
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import logging
import os
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from .llm import AnthropicProvider, OpenAIProvider, Provider, ScriptedProvider
from .runner import run_agent
from .signing import load_or_create_key, public_jwk
from .tools import ControlClient

log = logging.getLogger("agent")


class RunIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mandate_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$")


def provider_factory(env: dict[str, str]):
    kind = env.get("AGENT_LLM") or ("anthropic" if env.get("ANTHROPIC_API_KEY")
                                    else "openai" if env.get("OPENAI_API_KEY") else "scripted")

    def make(claims: dict[str, Any]) -> Provider:
        if kind == "anthropic":
            return AnthropicProvider(env["ANTHROPIC_API_KEY"], env.get("ANTHROPIC_MODEL", "claude-sonnet-5-5"))
        if kind == "openai":
            return OpenAIProvider(env["OPENAI_API_KEY"], env.get("OPENAI_MODEL", "gpt-4o-mini"),
                                  env.get("OPENAI_BASE_URL", "https://api.openai.com/v1"))
        return ScriptedProvider(claims)

    return kind, make


def build_app(env: dict[str, str] | None = None, control: ControlClient | None = None) -> FastAPI:
    env = dict(os.environ if env is None else env)
    link_token = env.get("AGENT_LINK_TOKEN", "dev-agent-link-token")
    control = control or ControlClient(env.get("CONTROL_AGENT_URL", "http://control:8100"), link_token,
                                       source_address=env.get("AGENT_SOURCE_ADDRESS") or None)
    key = load_or_create_key(env.get("AGENT_KEY_PATH"))
    kind, make_provider = provider_factory(env)
    runs: dict[str, dict[str, Any]] = {}
    tasks: set[asyncio.Task] = set()

    async def register_forever() -> None:
        delay = 1.0
        while True:
            try:
                status, _ = await control.post("/agent/v1/register",
                                               {"name": env.get("AGENT_NAME", "mandaturi-agent"), "jwk": public_jwk(key)})
                if status == 200:
                    log.info("registered with control")
                    return
            except Exception:
                pass
            await asyncio.sleep(delay)
            delay = min(delay * 2, 10)

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI):
        t = asyncio.create_task(register_forever())
        yield
        t.cancel()
        for task in tasks:
            task.cancel()
        await control.aclose()

    app = FastAPI(title="მანდატური — agent", lifespan=lifespan)
    app.state.runs = runs
    app.state.tasks = tasks
    app.state.public_jwk = public_jwk(key)

    @app.middleware("http")
    async def auth(request: Request, call_next):
        if request.url.path != "/health":
            if not hmac.compare_digest(request.headers.get("authorization", "").encode(), f"Bearer {link_token}".encode()):
                return JSONResponse({"error": "unauthorized"}, status_code=401)
        return await call_next(request)

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "llm": kind}

    @app.post("/runs", status_code=202)
    async def start(body: RunIn) -> dict:
        current = runs.get(body.mandate_id)
        if current and current["status"] == "running":
            return {"mandate_id": body.mandate_id, "status": "running"}
        runs[body.mandate_id] = {"status": "running", "summary": ""}

        async def go() -> None:
            try:
                state = await run_agent(body.mandate_id, control, key, make_provider)
                runs[body.mandate_id] = {"status": "finished", "summary": state.summary, "steps": len(state.log)}
            except Exception as exc:
                log.exception("run failed")
                runs[body.mandate_id] = {"status": "failed", "summary": type(exc).__name__}

        task = asyncio.create_task(go())
        tasks.add(task)
        task.add_done_callback(tasks.discard)
        return {"mandate_id": body.mandate_id, "status": "running"}

    @app.get("/runs")
    def list_runs() -> dict:
        return runs

    return app


app = build_app() if os.environ.get("AGENT_SKIP_AUTOAPP") != "1" else None
