"""Wiring: build Control and both apps; run both servers in one process.

`python -m app.main` starts the UI API on :8000 and the agent API on :8100 (inside the
container; CONTROL_UI_PORT / CONTROL_AGENT_PORT override them, e.g. for local test runs).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os

import uvicorn

from .api import build_agent_app, build_ui_app
from .audit import AuditLog
from .config import Settings
from .db import Database
from .events import EventBus
from .service import Control
from .shops import McpShopGateway
from .store import Store

log = logging.getLogger("control")


def build_control(settings: Settings, **overrides) -> Control:
    db = Database(settings.db_path)
    audit = AuditLog(db)
    store = Store(db)
    shops = overrides.pop("shops", None) or McpShopGateway(settings.shops_url, settings.merchants,
                                                           settings.shops_admin_token,
                                                           real_url=settings.realshops_url,
                                                           real_merchants=list(settings.real_shop_hosts))
    return Control(settings=settings, db=db, audit=audit, store=store, shops=shops, events=EventBus(store), **overrides)


async def housekeeping(control: Control, every: float = 2.0) -> None:
    """Expire approvals after 10 minutes; re-check payments whose outcome is unknown;
    hand mandates to the agent that it has not picked up yet."""
    while True:
        try:
            control.expire_approvals()
            await control.reconcile()
            await control.dispatch_waiting()
        except Exception:  # never let housekeeping die
            log.exception("housekeeping failed")
        await asyncio.sleep(every)


async def serve(settings: Settings) -> None:
    control = build_control(settings)
    ui = uvicorn.Server(uvicorn.Config(build_ui_app(control), host="0.0.0.0", port=int(os.environ.get("CONTROL_UI_PORT", "8000")), log_level="info"))
    agent = uvicorn.Server(uvicorn.Config(build_agent_app(control), host="0.0.0.0", port=int(os.environ.get("CONTROL_AGENT_PORT", "8100")), log_level="info"))
    task = asyncio.create_task(housekeeping(control))
    try:
        await asyncio.gather(ui.serve(), agent.serve())
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        control.db.close()


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    asyncio.run(serve(Settings.from_env()))


if __name__ == "__main__":
    main()
