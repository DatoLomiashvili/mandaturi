"""The real Compose network layout, attacked from inside the agent container.

Run with:  MANDATURI_COMPOSE_E2E=1 pytest e2e/test_compose.py
Needs Docker and the image `mandaturi-local-runtime:test` (or edit compose.isolation.yml).
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import httpx
import pytest

from test_e2e import User, jwk_of, wait_for

ROOT = Path(__file__).resolve().parents[1]
# the host ports Compose publishes (same defaults as docker-compose.yml)
CONTROL_PORT = int(os.environ.get("CONTROL_PORT", "47800"))
UI = f"http://127.0.0.1:{CONTROL_PORT}"
FILES = ["-f", "docker-compose.yml", "-f", "e2e/compose.isolation.yml"]
PROJECT = ["-p", "mandaturi-isolation"]

pytestmark = pytest.mark.skipif(os.environ.get("MANDATURI_COMPOSE_E2E") != "1", reason="set MANDATURI_COMPOSE_E2E=1")


def compose(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", "compose", *PROJECT, *FILES, *args], cwd=ROOT, capture_output=True,
                          text=True, check=check, timeout=180)


def in_agent(code: str) -> str:
    """Run Python inside the agent container and return its stdout."""
    r = compose("exec", "-T", "agent", "python", "-c", code, check=False)
    return (r.stdout + r.stderr).strip()


PROBE = """
import socket, sys
host, port = sys.argv[1] if len(sys.argv) > 1 else '{host}', {port}
try:
    s = socket.create_connection(('{host}', {port}), timeout=3)
    s.close(); print('CONNECTED')
except Exception as e:
    print('BLOCKED', type(e).__name__)
"""


def probe(host: str, port: int) -> str:
    return in_agent(PROBE.format(host=host, port=port))


@pytest.fixture(scope="module")
def topology():
    compose("down", "-v", check=False)
    compose("up", "-d", "--no-build")
    try:
        wait_for(lambda: httpx.get(f"{UI}/health", timeout=2).status_code == 200
                 if _up() else False, 60)
        wait_for(lambda: httpx.get(f"{UI}/agents", timeout=2).json(), 60)
        yield
    finally:
        logs = compose("logs", "--no-color", check=False).stdout
        (Path(__file__).parent / "compose-isolation.log").write_text(logs)
        compose("down", "-v", check=False)


def _up() -> bool:
    try:
        httpx.get(f"{UI}/health", timeout=2)
        return True
    except httpx.HTTPError:
        return False


def test_agent_cannot_reach_shops_or_payment(topology):
    assert probe("shops", 8001).startswith("BLOCKED")
    assert probe("payment", 8002).startswith("BLOCKED")


def test_agent_cannot_use_user_api_even_via_gateway(topology):
    out = in_agent("import urllib.request as u\n"
                   "try:\n u.urlopen('http://control:8000/health', timeout=3); print('OPEN')\n"
                   "except Exception as e: print(getattr(e, 'code', type(e).__name__))")
    assert out == "403"
    # the published port is bound to 127.0.0.1 on the host: not reachable through the gateway
    assert probe("172.31.250.1", CONTROL_PORT).startswith("BLOCKED")


def test_agent_api_not_published_to_host(topology):
    # only the UI API's port is published; asking Compose avoids probing ports on this machine
    assert compose("port", "control", "8100", check=False).returncode != 0
    assert compose("port", "control", "8000").stdout.strip() == f"127.0.0.1:{CONTROL_PORT}"


def test_merchant_network_has_no_internet(topology):
    # Docker's own flag (the probe below alone would pass in a sandbox without internet)
    inspect = subprocess.run(["docker", "network", "inspect", "-f", "{{.Internal}}", "mandaturi-isolation_merchant"],
                             capture_output=True, text=True, check=True)
    assert inspect.stdout.strip() == "true"
    r = compose("exec", "-T", "shops", "python", "-c",
                "import socket\ntry:\n socket.create_connection(('1.1.1.1', 443), timeout=3); print('OUT')\n"
                "except Exception as e: print('BLOCKED')", check=False)
    assert "BLOCKED" in r.stdout


def test_full_purchase_through_the_containers(topology):
    ui = httpx.Client(base_url=UI, headers={"Origin": "http://localhost:47801"}, timeout=30)
    user = User()
    assert ui.post(f"/users/{user.user_id}/keys", json={"jwk": jwk_of(user.key)}).status_code == 200
    agent_jwk = ui.get("/agents").json()[0]["jwk"]
    token, claims = user.mandate(agent_jwk)
    assert ui.post("/mandates", json={"token": token}).status_code == 200
    view = wait_for(lambda: (v := ui.get(f"/mandates/{claims['mandate_id']}").json())["paid"] > 0 and v, 60)
    assert view["paid"] == 2200 + 350
    q = {x["sku"] for x in ui.get("/quarantine").json()}
    assert {"bk-666", "bk-667", "bk-668", "st-299"} <= q
    assert ui.get("/audit/verify").json()["ok"]
    time.sleep(0.5)
