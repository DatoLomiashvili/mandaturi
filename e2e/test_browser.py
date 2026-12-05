"""The real UI in a real browser (Chrome via Playwright) against the running stack.

The browser generates the user's key with WebCrypto, signs the mandate and the
approval itself; the agent service does the shopping.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import httpx
import pytest

from stack import PORTS, UI_URL, WEB_URL

pw = pytest.importorskip("playwright.sync_api")

WEB = Path(__file__).resolve().parents[1] / "services" / "web"
SHOTS = Path(__file__).parent / "screenshots"
CHROME = shutil.which("google-chrome") or shutil.which("chromium")


def _port_free(port: int) -> bool:
    import socket
    with socket.socket() as sock:
        return sock.connect_ex(("127.0.0.1", port)) != 0


@pytest.fixture(scope="module")
def web(stack):
    # A preview server from an earlier run may still be shutting down on this port;
    # serving pages from it would make the test flaky, so wait until the port is free.
    deadline = time.time() + 15
    while not _port_free(PORTS["web"]) and time.time() < deadline:
        time.sleep(0.2)
    assert _port_free(PORTS["web"]), f"port {PORTS['web']} is taken by another process"
    env = os.environ | {"VITE_CONTROL_URL": UI_URL.replace("127.0.0.1", "localhost")}
    subprocess.run(["npm", "run", "build"], cwd=WEB, env=env, check=True, capture_output=True)
    proc = subprocess.Popen(["npx", "vite", "preview", "--port", str(PORTS["web"]), "--strictPort"], cwd=WEB, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    deadline = time.time() + 30
    while time.time() < deadline:
        assert proc.poll() is None, "vite preview exited early"
        try:
            if httpx.get(WEB_URL, timeout=1).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.3)
    yield WEB_URL
    os.killpg(proc.pid, 15)
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, 9)


@pytest.mark.skipif(CHROME is None, reason="no Chrome available")
def test_user_flow_screen_by_screen(web, stack):
    """The brandbook flow: ask, sign, watch the agent, approve, inspect a block, check the journal, revoke."""
    # a fresh user for this browser: clear keys registered by earlier API tests (demo endpoint)
    httpx.post(f"{UI_URL}/demo/reset-keys", json={}, headers={"Origin": WEB_URL})
    SHOTS.mkdir(exist_ok=True)
    errors: list[str] = []
    task = "ქართული ენის გრამატიკა და რვეული — ბრაუზერის ტესტი"
    with pw.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": 1280, "height": 900}, locale="ka-GE")
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        shot = lambda name: page.screenshot(path=SHOTS / f"{name}.png", full_page=True)

        # 1. the bank's home, then a broad permission by hand (the built-in agent then shops;
        #    with a user's Claude, the same request arrives from it over MCP)
        page.goto(web)
        page.get_by_text("შენი ბანკი").first.wait_for(timeout=15000)
        shot("01-home")
        page.goto(f"{web}/#/new/{task}")

        # 2. new mandate, prefilled with the task
        page.get_by_text("ახალი მანდატი").first.wait_for()
        assert page.get_by_label("დავალება აგენტს").input_value() == task
        # categories and shop filled in from the request, before anything is signed
        page.get_by_text("კატეგორია და მაღაზია ამის მიხედვით შევავსე").wait_for(timeout=10000)
        for name in ("წიგნები", "საკანცელარიო", "წიგნის მაღაზია"):
            assert page.get_by_role("button", name=name, exact=True).first.get_attribute("aria-pressed") == "true", name
        # where it goes is signed into the mandate (D52): with no address yet, add one in the form
        no_address = page.get_by_text("მისამართი ჯერ არ გაქვს")
        no_address.or_(page.locator('[role="radio"]')).first.wait_for(timeout=10000)  # addresses loaded
        if no_address.is_visible():
            page.get_by_label("სახელი", exact=True).fill("სახლი")
            page.get_by_label("მიმღები", exact=True).fill("ნინო ბერიძე")
            page.get_by_label("ტელეფონი", exact=True).fill("+995 555 12 34 56")
            page.get_by_label("ქუჩა და ნომერი", exact=True).fill("ჭავჭავაძის გამზ. 12")
            page.get_by_role("button", name="შენახვა", exact=True).click()
        page.locator('[role="radio"][aria-checked="true"]').first.wait_for(timeout=10000)
        page.get_by_label("ავტოლიმიტი, ₾").fill("20")
        shot("02-new-mandate")
        page.get_by_role("button", name="ხელმოწერა და გააქტიურება").click()

        # 3. the agent works; the cart is over the limit, so it stops and asks
        page.get_by_text("მანდატურმა შეაჩერა").wait_for(timeout=40000)
        shot("03-agent-waiting")
        page.get_by_role("button", name="ნახვა და დასტური").click()

        # 4. approval screen
        page.get_by_text("რატომ შეჩერდა").wait_for()
        page.get_by_text("მანდატთან შედარება").wait_for()
        shot("04-approval")
        page.get_by_role("button", name="ვადასტურებ").click()
        page.get_by_role("button", name="აგენტთან დაბრუნება").click()

        # 5. paid
        page.get_by_text("გადავიხადე").wait_for(timeout=30000)
        # the order's head says it is bought (the agent's report card is not shown for a bought order)
        page.get_by_text("ნაყიდია", exact=True).first.wait_for(timeout=30000)
        shot("05-agent-done")

        # 6. a product the firewall blocked, with the hidden instruction marked
        #    (a finished order folds its steps away: open them first)
        #    The list closes itself when the run ends, so wait for that before opening it.
        steps = page.locator("details", has_text="რა გააკეთა აგენტმა")
        steps.get_by_text(re.compile(r"ნახვა · \d+")).wait_for(timeout=30000)
        steps.locator("summary").click()
        page.get_by_role("button", name="საუკეთესო წიგნი").first.click()
        page.get_by_text("მანიპულაცია დაიბლოკა").wait_for()
        page.locator("mark").first.wait_for()
        shot("06-blocked")

        # 7. home with an active mandate, and the journal for the jury
        page.goto(f"{web}/#/home")
        page.get_by_text("ბოლოს დასრულებული").wait_for()
        shot("07-home-active")
        page.get_by_role("button", name="ჟურნალი").click()
        page.get_by_role("heading", name="ჟურნალი").wait_for()
        # intact, or broken if the audit-tampering e2e test ran first in this session
        page.get_by_text(re.compile("ჯაჭვი (მთელია|გაწყვეტილია)")).first.wait_for(timeout=10000)
        shot("08-journal")

        # 8. revoke from the agent screen
        page.goto(f"{web}/#/mandates")
        page.get_by_text("ბრაუზერის ტესტი").first.click()
        page.get_by_role("button", name="შეკვეთის გაუქმება").click()
        page.get_by_role("button", name="დიახ, გააუქმე").click()  # revoking asks once more
        # the revocation lands in the step list, which a finished order keeps folded
        page.get_by_text("მანდატი გააუქმე").wait_for(state="attached", timeout=10000)
        shot("09-revoked")

        mobile = browser.new_page(viewport={"width": 390, "height": 844})
        mobile.goto(f"{web}/#/journal")
        mobile.get_by_role("heading", name="ჟურნალი").wait_for(timeout=15000)
        mobile.screenshot(path=SHOTS / "10-journal-mobile.png", full_page=True)
        browser.close()

    latest = next(m for m in httpx.get(f"{UI_URL}/mandates").json() if m["claims"]["task"] == task)
    assert latest["status"] == "revoked" and latest["paid"] > 0
    assert not [e for e in errors if "favicon" not in e], errors


@pytest.mark.skipif(CHROME is None, reason="no Chrome available")
def test_form_fills_scope_from_the_request(web, stack):
    """A fridge request fills in the appliances category, the electronics shop and the budget;
    the user can still widen it to any category, and the form says what that means."""
    httpx.post(f"{UI_URL}/demo/reset-keys", json={}, headers={"Origin": WEB_URL})  # a new browser, a new key
    SHOTS.mkdir(exist_ok=True)
    with pw.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": 430, "height": 932}, locale="ka-GE")
        page.goto(f"{web}/#/new/მაცივარი მინდა, 700 ლარამდე")
        page.get_by_text("კატეგორია და მაღაზია ამის მიხედვით შევავსე").wait_for(timeout=10000)
        assert page.get_by_role("button", name="საყოფაცხოვრებო ტექნიკა").get_attribute("aria-pressed") == "true"
        assert page.get_by_role("button", name="ტექნიკის მაღაზია").get_attribute("aria-pressed") == "true"
        assert page.get_by_role("button", name="წიგნის მაღაზია").get_attribute("aria-pressed") == "false"
        assert page.get_by_label("ბიუჯეტი, ₾").input_value() == "700"
        page.screenshot(path=SHOTS / "09-form-suggested.png", full_page=True)

        page.get_by_role("button", name="სხვა კატეგორია").click()
        page.get_by_text("სპორტი და ტანსაცმელი").wait_for()
        page.screenshot(path=SHOTS / "10-form-all-categories.png", full_page=True)

        page.get_by_label("ნებისმიერი კატეგორია").check()
        page.get_by_text("ზღვარს მხოლოდ ბიუჯეტი და ავტოლიმიტი სვამს").wait_for()
        page.screenshot(path=SHOTS / "11-form-any-category.png", full_page=True)

        page.get_by_label("დავალება აგენტს").fill("კოსმოსური ხომალდი")
        page.get_by_text("ამას მაღაზიებში ვერ ვპოულობ").wait_for(timeout=10000)
        # the user took the fields over by hand: a new request does not overwrite them
        assert page.get_by_label("ნებისმიერი კატეგორია").is_checked()
        browser.close()
