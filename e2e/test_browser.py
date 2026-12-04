"""The real UI in a real browser (Chrome via Playwright) against the running stack.

The browser generates the user's key with WebCrypto, signs the mandate and the
approval itself; the agent service does the shopping.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

import httpx
import pytest

pw = pytest.importorskip("playwright.sync_api")

WEB = Path(__file__).resolve().parents[1] / "services" / "web"
SHOTS = Path(__file__).parent / "screenshots"
CHROME = shutil.which("google-chrome") or shutil.which("chromium")


@pytest.fixture(scope="module")
def web(stack):
    env = os.environ | {"VITE_CONTROL_URL": "http://localhost:8000"}
    subprocess.run(["npm", "run", "build"], cwd=WEB, env=env, check=True, capture_output=True)
    proc = subprocess.Popen(["npx", "vite", "preview", "--port", "5173", "--strictPort"], cwd=WEB, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    deadline = time.time() + 30
    while time.time() < deadline:
        try:
            if httpx.get("http://localhost:5173", timeout=1).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.3)
    yield "http://localhost:5173"
    os.killpg(proc.pid, 15)


@pytest.mark.skipif(CHROME is None, reason="no Chrome available")
def test_user_signs_mandate_approves_and_revokes_in_browser(web, stack):
    # a fresh user for this browser: clear keys registered by earlier API tests (demo endpoint)
    httpx.post("http://localhost:8000/demo/reset-keys", json={}, headers={"Origin": "http://localhost:5173"})
    SHOTS.mkdir(exist_ok=True)
    errors: list[str] = []
    with pw.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": 1440, "height": 1000}, locale="ka-GE")
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.goto(web)
        page.get_by_text("გასაღები ამ ბრაუზერშია").wait_for(timeout=15000)
        page.get_by_text("პირდაპირი კავშირი").wait_for(timeout=15000)
        page.screenshot(path=SHOTS / "01-empty.png", full_page=True)

        new = page.get_by_role("button", name="ახალი მანდატი")
        if new.count():  # other tests already created mandates: open the form explicitly
            new.click()
        page.get_by_label("ავტოლიმიტი, ₾").fill("20")
        page.get_by_label("რა უნდა იყიდოს აგენტმა").fill("ქართული ენის გრამატიკა და რვეული — ბრაუზერის ტესტი")
        page.get_by_role("button", name="ხელმოწერა და გაშვება").click()

        card = page.locator("article", has_text="ქართული ენის გრამატიკა").filter(has=page.get_by_role("button", name="დადასტურება"))
        card.first.wait_for(timeout=40000)
        page.screenshot(path=SHOTS / "02-approval.png", full_page=True)
        card.first.get_by_role("button", name="დადასტურება").click()

        mine = page.locator("article", has_text="ბრაუზერის ტესტი").first
        mine.get_by_text("25,50").first.wait_for(timeout=40000)  # paid amount shown in the meter
        page.screenshot(path=SHOTS / "03-paid.png", full_page=True)

        mine.get_by_role("button", name="გაუქმება").click()
        # a revoked mandate leaves the active list and the ledger reports it
        mine.wait_for(state="detached", timeout=10000)
        page.get_by_text("მანდატი გაუქმდა").first.wait_for(timeout=10000)
        page.get_by_text("დასრულებული მანდატები").click()
        page.screenshot(path=SHOTS / "04-revoked.png", full_page=True)

        mobile = browser.new_page(viewport={"width": 390, "height": 844})
        mobile.goto(web)
        mobile.get_by_text("რა ხდება ახლა").wait_for(timeout=15000)
        mobile.screenshot(path=SHOTS / "05-mobile.png", full_page=True)
        browser.close()

    mandates = httpx.get("http://localhost:8000/mandates").json()
    latest = next(m for m in mandates if "ბრაუზერის ტესტი" in m["claims"]["task"])
    assert latest["status"] == "revoked" and latest["paid"] > 0
    assert not [e for e in errors if "favicon" not in e], errors
