"""Start the whole back end as local processes (no Docker), for end-to-end tests.

    python e2e/stack.py            # starts everything, Ctrl+C to stop

Addresses mirror the Compose setup. The agent talks to control from 127.0.0.2, and
control is started with AGENT_IP=127.0.0.2, so the network guard is exercised too.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
SERVICES = ROOT / "services"
AGENT_IP = "127.0.0.2"
LINK = "e2e-link-token"

# Ports for local test runs, away from common ones (8000, 5173, ...). Override with E2E_PORT_BASE.
BASE = int(os.environ.get("E2E_PORT_BASE", "47810"))
PORTS = {"control": BASE, "shops": BASE + 1, "payment": BASE + 2, "control_agent": BASE + 3,
         "agent": BASE + 4, "web": BASE + 5}
UI_URL = f"http://127.0.0.1:{PORTS['control']}"
AGENT_API_URL = f"http://127.0.0.1:{PORTS['control_agent']}"
WEB_URL = f"http://localhost:{PORTS['web']}"

URLS = {
    "shops": f"http://127.0.0.1:{PORTS['shops']}/health",
    "payment": f"http://127.0.0.1:{PORTS['payment']}/health",
    "control": f"{UI_URL}/health",
    "agent": f"http://127.0.0.1:{PORTS['agent']}/health",
}


def env_for(workdir: Path) -> dict[str, dict[str, str]]:
    common = {"PYTHONUNBUFFERED": "1"}
    return {
        "shops": common | {"SHOPS_ADMIN_TOKEN": "e2e-admin"},
        # no callback delay: API tests read the outcome straight after paying
        "payment": common | {"MOCK_GATEWAY_SECRET": "e2e-gw", "MOCK_TIMEOUT_DELAY": "8", "MOCK_SETTLE_DELAY": "2",
                             "MOCK_CALLBACK_DELAY": "0"},
        "control": common | {
            "CONTROL_DB_PATH": str(workdir / "control.sqlite3"),
            "SHOPS_URL": f"http://127.0.0.1:{PORTS['shops']}", "SHOPS_ADMIN_TOKEN": "e2e-admin",
            "MOCK_GATEWAY_URL": f"http://127.0.0.1:{PORTS['payment']}", "MOCK_GATEWAY_SECRET": "e2e-gw",
            "PAYMENT_CALLBACK_URL": f"{UI_URL}/payments/callback",
            "AGENT_URL": f"http://127.0.0.1:{PORTS['agent']}", "AGENT_LINK_TOKEN": LINK, "AGENT_IP": AGENT_IP,
            "CONTROL_UI_PORT": str(PORTS["control"]), "CONTROL_AGENT_PORT": str(PORTS["control_agent"]),
            "WEB_ORIGINS": WEB_URL, "WEB_URL": WEB_URL, "PUBLIC_BASE_URL": UI_URL,
            "DEMO_MODE": "1", "TEST_CATALOGS": "1",  # these tests shop in the test catalogs
        },
        "agent": common | {
            "CONTROL_AGENT_URL": AGENT_API_URL, "AGENT_LINK_TOKEN": LINK,
            "AGENT_SOURCE_ADDRESS": AGENT_IP, "AGENT_KEY_PATH": str(workdir / "agent_key.pem"),
            "AGENT_LLM": os.environ.get("E2E_AGENT_LLM", "scripted"),
            **{k: v for k, v in os.environ.items() if k.startswith(("ANTHROPIC_", "OPENAI_"))},
        },
    }


COMMANDS = {
    "shops": ["-m", "uvicorn", "app.server:app", "--host", "127.0.0.1", "--port", str(PORTS["shops"])],
    "payment": ["-m", "uvicorn", "app.server:app", "--host", "127.0.0.1", "--port", str(PORTS["payment"])],
    "control": ["-m", "app.main"],
    "agent": ["-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(PORTS["agent"])],
}


class Stack:
    def __init__(self, workdir: Path | None = None) -> None:
        self.workdir = workdir or Path(tempfile.mkdtemp(prefix="mandaturi-e2e-"))
        self.procs: dict[str, subprocess.Popen] = {}

    def start(self) -> Stack:
        import socket

        # processes from an earlier run may still be releasing their ports
        deadline = time.time() + 15
        ports = [PORTS[k] for k in ("control", "shops", "payment", "control_agent", "agent")]
        def busy() -> list[int]:
            out = []
            for port in ports:
                with socket.socket() as sock:
                    if sock.connect_ex(("127.0.0.1", port)) == 0:
                        out.append(port)
            return out
        while busy() and time.time() < deadline:
            time.sleep(0.2)
        if busy():
            raise RuntimeError(f"ports still in use: {busy()}")
        envs = env_for(self.workdir)
        for name in ("shops", "payment", "control", "agent"):
            log = open(self.workdir / f"{name}.log", "w")
            self.procs[name] = subprocess.Popen(
                [sys.executable, *COMMANDS[name]], cwd=SERVICES / name,
                env=os.environ.copy() | envs[name], stdout=log, stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        self.wait_healthy()
        # the agent registers its key with control on start-up
        deadline = time.time() + 20
        while time.time() < deadline:
            if httpx.get(f"{UI_URL}/agents").json():
                return self
            time.sleep(0.3)
        raise RuntimeError("agent did not register")

    def wait_healthy(self, timeout: float = 40) -> None:
        deadline = time.time() + timeout
        pending = dict(URLS)
        while pending and time.time() < deadline:
            for name, url in list(pending.items()):
                try:
                    if httpx.get(url, timeout=1).status_code == 200:
                        pending.pop(name)
                except httpx.HTTPError:
                    pass
            time.sleep(0.3)
        if pending:
            self.stop()
            raise RuntimeError(f"not healthy: {sorted(pending)}; logs in {self.workdir}")

    def stop(self) -> None:
        for p in self.procs.values():
            try:
                os.killpg(p.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        for p in self.procs.values():
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGKILL)

    def log(self, name: str) -> str:
        return (self.workdir / f"{name}.log").read_text(errors="replace")


if __name__ == "__main__":
    s = Stack().start()
    print(f"stack up; logs in {s.workdir}. Ctrl+C to stop.")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        s.stop()
