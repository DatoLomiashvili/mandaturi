# მანდატური (Mandaturi)

A control layer between an AI shopping agent and payments. The user signs a mandate
(budget, per-purchase limit, categories, shops, expiry). The agent shops on its own, but every
payment passes through the control layer, which answers **allow / ask / block**. The agent holds
no payment keys and has no network route to shops or payments.

GAIA National AI Hackathon 2026, agentic payments.

## Setup & Run

Needs Docker with Compose (Docker Desktop on a Mac). Nothing else: every service builds in its container.

```bash
git clone https://github.com/DatoLomiashvili/mandaturi.git
cd mandaturi
docker compose up --build
```

Open http://localhost:47801. No `.env` is needed for the demo: every secret has a development default.

**Ports on your computer:** only two, `47800` (control's API) and `47801` (the web UI), chosen to avoid
common ones like 8000 or 5173. If either is taken, set `CONTROL_PORT` / `WEB_PORT` in `.env`.
The test suites use `47810`–`47815` (change with `E2E_PORT_BASE`).
To set your own secrets, a Flitt test merchant or an LLM key, copy `.env.example` to `.env`.

Without an LLM key the agent uses a built-in scripted shopper, so the demo works offline.
With `ANTHROPIC_API_KEY` (or `OPENAI_API_KEY`) in `.env`, a real model plans the purchases.

## Use your own Claude as the shopping agent (MCP)

The `mcp` service exposes the agent's tools as an MCP server on `http://localhost:47802/mcp`
(change with `MCP_PORT`). Your Claude then shops for real: it searches, asks you about sizes, and
asks your bank for a permission, which you approve on the bank side of the page.

**Real shops.** Claude searches the web itself. When it wants a product, it gives Mandaturi the
product page's link; Mandaturi opens that page and reads the shop's own product data (name, price,
availability), and that is what you approve. Supported, in Georgia: zoommer.ge, alta.ge, ee.ge,
kontakt.ge, megatechnica.ge, pcshop.ge (electronics), extra.ge, mymarket.ge (marketplaces), gorgia.ge,
domino.com.ge (home), biblusi.ge (books), pharmadepot.ge, gpc.ge (pharmacy), europroduct.ge (groceries);
abroad: apple.com, ikea.com, lookfantastic.com. The list lives in
`services/realshops/app/server.py` (`SHOPS`); control, the bank app and Claude (`list_shops`) all read
it from there. Before opening a page, Mandaturi reads the site's robots.txt and follows it; nothing
else is opened (no search pages, carts or accounts). A foreign price is converted to lari at the
National Bank of Georgia's official rate of the day, and the bank app shows both. Big marketplaces
(Amazon, eBay, AliExpress, Temu…) are not on the list: their pages carry no product data a plain
reader can see, or they turn automated readers away (DECISIONS D53).
**Orders are simulated:** nothing is bought at the shop, the price is read again right before paying,
and the money goes to the test bank.

**Test shops.** "პროფილი → მაღაზიები" switches Mandaturi's own five invented shops on, next to the
real ones. Some of their products carry instructions for the AI (Georgian, English, Russian, hidden
characters, HTML comments, base64); Claude's search goes through the firewall, which removes them.
The built-in scripted agent (`#/new/<request>`, no Claude) shops only in the test shops, so switch
them on for it.

Claude Code:

```bash
claude mcp add --transport http mandaturi http://localhost:47802/mcp
```

Claude Desktop (in `claude_desktop_config.json`, with the stack running):

```json
{ "mcpServers": { "mandaturi": { "command": "docker",
    "args": ["exec", "-i", "mandaturi-mcp-1", "python", "-m", "app.mcp_server", "stdio"] } } }
```

Then ask it, for example: „მიყიდე AirPods 4, 400 ლარამდე“. It gets exactly what the built-in
agent gets: search, product, permission request, checkout, pay, wait, status messages. While it
looks, the bank's home screen shows live what it searched and which product pages Mandaturi read for
it, and its permission request carries that list, so you see what it compared before you approve. It cannot
reach the shops or the bank, it never sees payment details, and it cannot sign a permission. It has
its own agent key, so the permission you sign is bound to it, and anything outside it is blocked.

## How the AI does the task

The shopping assistant is an AI agent with tools, not a chatbot with a card. It never holds a payment
key, a card number or the delivery address, and it has no network route to the shops or the bank: its
only tools are Mandaturi's agent API. What it may buy is decided by a mandate the user signs in the
bank app; whether a payment goes through is decided by Mandaturi's policy engine, not by the model.

With your own Claude (over MCP), one purchase goes like this:

1. **Find the shops.** `list_shops` returns the real shops Mandaturi can read (and tells the bank app
   that a new search has begun).
2. **Search and compare.** Claude searches the web itself (`site:zoommer.ge airpods`) and reports each
   search with `report_search`. For every product it considers, it calls `lookup_product` with the
   page's link: Mandaturi opens the page itself and reads the shop's own product data (schema.org
   JSON-LD), so the price and stock the user sees come from the shop, not from the model. Claude explains
   what it ruled out with `post_update`. The bank app shows all of this live.
3. **Ask for permission.** `request_purchase_permission` (these exact items) or
   `request_open_permission` (choose within a budget, a per-purchase limit, categories and shops).
   The user sees what was compared, picks the delivery address and signs the mandate with a key that
   lives in their browser. If a product comes in sizes or colours and the page is not the exact one,
   Mandaturi refuses and tells Claude to ask the user.
4. **Buy.** `create_checkout` builds the cart at the shop, `pay` asks the bank. The policy engine
   checks the signed mandate against the cart Mandaturi fetched itself and answers
   **allow** (paid), **ask** (the user approves or denies in the bank app; `wait_for_payment`) or
   **block** (with a reason in Georgian; the model is told not to work around it).
5. **Report.** `post_update(final=true)` closes the order with a summary.

Shop data is untrusted. Products from the test shops pass through a firewall that removes instructions
aimed at the AI (Georgian, English, Russian, invisible characters, HTML comments, base64) before the
model sees them, and quarantines the product.

**The built-in agent** (`#/new/<request>`, no Claude needed) shops the test shops with the same kind
of tools in its own loop (`services/agent/app/runner.py`, up to 120 steps): with `ANTHROPIC_API_KEY` Claude plans it through
the Messages API with tool use, with `OPENAI_API_KEY` any OpenAI-compatible model does, and with no
key a deterministic scripted shopper does, so the demo also works offline.

## Technologies, AI models and protocols

| Area | What we use |
|---|---|
| AI agent | Your own **Claude** (Claude Code or Claude Desktop) over **MCP**; or the built-in agent with Claude via the Anthropic Messages API (`ANTHROPIC_MODEL`, default `claude-sonnet-5-5`), any OpenAI-compatible model (`OPENAI_MODEL`, default `gpt-4o-mini`), or a scripted shopper without a key |
| Agent ↔ bank | **Model Context Protocol** (MCP Python SDK 2.3.0, streamable HTTP and stdio) for Claude; a REST agent API for the built-in agent |
| Mandates | Modelled on **AP2** (Agent Payments Protocol v0.2) open and closed mandates, signed as **JWTs with ES256** (ECDSA P-256), algorithm pinned, `cnf` key binding (RFC 7800), JWK thumbprints (RFC 7638); see DECISIONS D4, D6 |
| User's key | **WebCrypto** in the browser: generated and kept there, never sent; the bank stores only the public key |
| Policy engine | A pure `decide()` function in Python: 14 ordered checks (table below), every decision explained in Georgian |
| Firewall | Rule-based detection of prompt injection in shop data: multilingual patterns, Unicode normalisation, invisible characters, HTML comments, base64 |
| Audit log | Append-only **SHA-256 hash chain** in SQLite, verified live; the browser remembers the last hash it saw |
| Real shops | Reads public product pages: **schema.org** Product / ProductGroup JSON-LD, follows **robots.txt**, converts foreign prices at the **National Bank of Georgia**'s official daily rate |
| Payments | A mock bank shaped like **TBC E-Commerce** (create → callback → status → cancel); a **Flitt** test-mode adapter |
| Live updates | **Server-Sent Events** from control to the bank app |
| Backend | Python 3.12, **FastAPI**, Pydantic, Uvicorn, httpx, PyJWT + cryptography, SQLite (WAL) |
| Frontend | **React 19**, TypeScript, Vite, Tailwind CSS 4, Noto Georgian fonts, Phosphor icons |
| Isolation | **Docker Compose** with separate networks: the agent cannot reach shops or the bank; the shop network has no internet except the real-shop reader |
| Tests | pytest (unit, ~380 across services), end-to-end over real processes with **Playwright** + Chrome, a Compose test that attacks from inside the agent container |

## A two-minute demo

The page at http://localhost:47801 is **your bank's app**, where Mandaturi runs. The shopping
assistant is **your own Claude**, connected over MCP (see the section above): put it next to the page.

1. **Ask Claude.** „მიყიდე AirPods 4, 400 ლარამდე". It searches zoommer.ge, alta.ge and ee.ge, has
   Mandaturi read each product page, and the bank's home screen shows live what it searched, what it
   compared (price, stock) and why it picked one. (Pick something the shops on the list sell: none of
   them sells shoes or clothes.)
2. **It asks what it cannot know.** Where a product comes in sizes, colours or volumes and the page
   is not the exact one, Mandaturi refuses the request and tells Claude to ask you.
3. **The bank asks you.** Claude's request appears under "ნებართვას ითხოვს" with exactly what, which
   shop and how much (looked up by Mandaturi, not taken from Claude). "ნებართვა" signs it with your
   key. You also choose where it goes, from your addresses in Georgia or abroad (a transport
   company's warehouse); the bank gives the address to that shop only, and Claude never sees the street
   or the phone. Any other item, size, a higher price or another address is then blocked
   (`item_not_in_mandate`, `delivery_not_in_mandate`). Addresses live under "პროფილი".
4. **Claude buys and reports.** The order shows each step and each of the bank's verdicts.
5. **Let it choose.** Ask Claude to choose within limits: it sends an open request (budget,
   per-purchase limit, categories, shops) that you can change before signing. Over the limit, a payment
   becomes an "ask" that you approve or deny in the bank app within 10 minutes.
6. **Without Claude:** `#/new/<request>` opens a broad permission by hand, and the built-in scripted
   agent shops.
7. **Try to cheat.** With the test shops on (a real shop's price cannot be changed), change a test
   product's price in "პროფილი" while an approval waits: the signed cart no longer matches the shop's,
   so the payment is blocked (`cart_changed`).
8. **Break the bank.** In "პროფილი" switch the test card. "ბანკი უარყოფს": declined, the budget is
   free again. "ბანკი იგვიანებს": the money moves but no reply and no callback come; control finds out
   by asking. "ბანკი დუმს": nothing comes and nothing is paid; the payment expires and the money is freed.
   Every payment shows "ბანკს გავუგზავნე" first and "გადავიხადე" only after control has asked the bank.
9. **Pull the plug.** "შეკვეთის გაუქმება" (asks once more) revokes the mandate: every further payment
   is blocked, and a waiting price watch stops.
10. **Check the record.** The audit log's hash chain is verified live; the browser remembers the last
    hash it saw, so a rewritten log is noticed.

## Architecture

```
 bank app :47801 (React)                                  ┌─ policy engine (pure decide())
 user key in the browser (WebCrypto) ──► control :47800 ──┤  firewall · approvals · audit log
                                          UI API          │  payment adapters · SSE
                                                          │
 your Claude ──MCP──► mcp :47802 ─┐                       │
                                  ├────► control :8100 ───┘
 built-in agent :8003 ────────────┘       agent API
   (agent keys; agentnet: no route to shops or the bank;
    the built-in agent may call an LLM API)
                                                          │
                              merchant network (internal) ▼
                              ├─ realshops :8005  reads real shops' product pages (has internet)
                              ├─ shops :8001      MCP: five test shops /tsignebi /teqnika /sakhli /marketi /sporti
                              └─ payment :8002    mock bank, TBC E-Commerce shape
                                                  (create → callback → status → cancel)
```

| Service | Folder | What it does |
|---|---|---|
| control | `services/control` | Mandate registry, firewall, policy engine, approvals, payments, audit log, SSE |
| shops | `services/shops` | Five mock Georgian shops (books, electronics, home, supermarket, sport) as MCP servers with JSON catalogs |
| payment | `services/payment` | Mock bank with TBC E-Commerce's paths and fields: access token, create, callback, status, cancel (refund). Test tokens: `tok_ok`, `tok_declined`, `tok_timeout`, `tok_expired` |
| agent | `services/agent` | Tool-calling loop; its only tools are control's agent API |
| mcp | `services/agent` (`app/mcp_server.py`) | The same tools as an MCP server, so your own Claude can be the agent |
| realshops | `services/realshops` | Reads real shops' product pages by link (schema.org data), in Georgia and abroad; simulated carts at live prices |
| web | `services/web` | React UI: sign, watch, approve, revoke, inspect |

Every design choice, with its reason and trade-off: **[DECISIONS.md](DECISIONS.md)**.

### Policy rules (`services/control/app/policy.py`)

| # | Check | Result |
|---|---|---|
| 1 | Both signatures valid; closed mandate signed by the `cnf` key | block `bad_signature` |
| 2 | `nbf ≤ now < exp` | block `mandate_expired` |
| 2a | Mandate not revoked by the user | block `mandate_revoked` |
| 3 | Merchant allowed | block `merchant_not_allowed` |
| 4 | Every line's category allowed (skipped if the user signed "any category") | block `category_not_allowed` |
| 4b | If the user signed for exact items: every line is one of them, same variant, no more, no dearer | block `item_not_in_mandate` |
| 4c | The shop's cart goes to exactly the delivery address the user signed | block `delivery_not_in_mandate` |
| 4a | Payment method allowed | block `payment_method_not_allowed` |
| 5 | Currency matches | block `currency_mismatch` |
| 6 | Signed cart equals the checkout control fetched itself | block `cart_changed` |
| 7 | `spent + total ≤ budget_total` | block `budget_exceeded` |
| 8 | Credit and `credit_requires_human` | ask `credit_requires_human` |
| 9 | `total` (plus what the agent paid unasked at this shop in the last 10 minutes) `> auto_limit_per_purchase` | ask `over_auto_limit` |
| 10 | Otherwise | allow `within_mandate` |

## Tests

Unit tests per service, end-to-end tests over real processes, and a Compose test of the networks.

```bash
# unit tests, per service (Python 3.12+)
cd services/control   && pip install -e ".[dev]" && pytest   # 326: policy, mandates, firewall, payments, service, API
cd services/shops     && pip install -e ".[dev]" && pytest   # 10: MCP tools over the real SDK
cd services/payment   && pip install -e ".[dev]" && pytest   # 8: create, callback, status, cancel
cd services/agent     && pip install -e ".[dev]" && pytest   # 16: signing, loop, MCP tools, fake LLM servers
cd services/realshops && pip install -e ".[dev]" && pytest   # 19: page reading, robots.txt, exchange rate

# end to end: all services as real processes + Chrome (needs the four services' deps,
# `pip install playwright`, Chrome, and `npm ci` in services/web)
# Linux only: the agent runs on 127.0.0.2, which macOS does not have (on a Mac, run it in a Linux container)
cd e2e && pytest test_e2e.py test_browser.py

# the real Compose networks, attacked from inside the agent container
MANDATURI_COMPOSE_E2E=1 pytest e2e/test_compose.py
```

Inside Docker, with the stack running: `docker compose exec control python -m pytest -p no:cacheprovider`
(likewise for shops, payment, agent). `docker compose run` does not work for control and agent while
the stack is up, because their fixed addresses on the agent network are already taken.

## Real vs mock

| Part | Status |
|---|---|
| Mandate and approval signatures (ES256 JWT, `cnf` key binding) | **Real** cryptography. The user's key is generated in the browser and never leaves it |
| Mandate format | Imitates AP2 v0.2 open/closed mandates with plain JWTs (not SD-JWT); `allowed_categories` / `any_category`, `credit_requires_human` and revocation are our extensions |
| Policy engine, firewall, approvals, audit log | **Real**: they decide on real signatures, real carts and real amounts |
| Network isolation | **Real** Docker networks; attacked from inside the agent container in tests |
| Shops, real | **Real data, simulated orders**: 17 shops (14 Georgian, 3 abroad) read live from their public product pages; foreign prices converted at the National Bank of Georgia's official rate; carts and payment are simulated |
| Shops, test | **Mock**: five invented Georgian shops with hostile products, JSON catalogs served over real MCP (SDK 2.3.0); on with the demo switch |
| Payment, default | **Mock** bank that copies TBC E-Commerce's paths, fields and callback behaviour (the callback carries only the payment id; control then asks for the status). No real money, no card data. Not TBC's API: `test_token` in place of a saved card, `Idempotency-Key`, lookup by our order id, and the statuses `Refunded` / `PartiallyRefunded` are our additions |
| Refunds | **Real** logic against the mock bank: signed by the user's key, sent as TBC's cancel, full or partial, returned to the mandate's budget only when the bank confirms. The shops are not told (they have no orders) |
| Payment, Flitt | **Test mode** only (public test merchant 1549901 is enforced in code). Implemented from Flitt's docs and tested against a simulation; the live sandbox call has not been made from the build environment |
| Agent | **Real** tool-calling loop. With an API key a real model plans; without one, a deterministic scripted shopper |
| User accounts | **Mock**: one demo user, `demo-user`; first key registered is trusted |

## Layout

```
docker-compose.yml   .env.example   DECISIONS.md
services/control     app/{policy,mandates,models,firewall,matching,taxonomy,service,api,store,audit,payments/…}.py
services/shops       app/server.py, app/catalogs/*.json
services/payment     app/server.py
services/agent       app/{main,runner,tools,llm,matching,signing}.py
services/web         src/{App.tsx, screens/, components/, lib/}
e2e/                 stack.py, test_e2e.py, test_browser.py, test_compose.py, compose.isolation.yml
```
