# მანდატური (Mandaturi)

A control layer between an AI shopping agent and payments. The user signs a mandate
(budget, per-purchase limit, categories, shops, expiry). The agent shops on its own, but every
payment passes through the control layer, which answers **allow / ask / block**. The agent holds
no payment keys and has no network route to shops or payments.

GAIA National AI Hackathon 2026, agentic payments.

## Run it

```bash
docker compose up --build
```

Open http://localhost:47801. No `.env` is needed for the demo: every secret has a development default.

**Ports on your computer:** only two, `47800` (control's API) and `47801` (the web UI), chosen to avoid
common ones like 8000 or 5173. If either is taken, set `CONTROL_PORT` / `WEB_PORT` in `.env`.
The test suites use `47810`–`47815` (change with `E2E_PORT_BASE`).
To set your own secrets, a Flitt test merchant or an LLM key, copy `.env.example` to `.env`.

Without an LLM key the agent uses a built-in scripted shopper, so the demo works offline.
With `ANTHROPIC_API_KEY` (or `OPENAI_API_KEY`) in `.env`, a real model plans the purchases.

## A two-minute demo

The page shows two parties side by side (on a phone, a switch at the top): on the left the **AI
assistant** (simulated), on the right **your bank**, where Mandaturi runs. The assistant shops; it
cannot pay without a permission you sign on the bank side.

1. **Ask the assistant.** Type "კედები" (or tap an example). It checks the shops and asks what it
   cannot know: the size, and how much at most.
2. **Choose.** It shows what it found, what does not fit and why, and what Mandaturi's filter hid
   (products whose descriptions carry instructions for the AI). Its pick is marked; change it if you like.
3. **The bank asks you.** "ბანკს ნებართვა ვთხოვო" sends a permission request to the bank side, which
   shows exactly what for. "ნებართვა" signs it with your key; any other item, size or a higher price
   is then blocked (`item_not_in_mandate`). Back in the chat, the assistant reports each step and each
   of the bank's verdicts.
4. **Or let it wait.** "დაელოდე, სანამ გაიაფდება": set a price and days. Lower the price in
   "პროფილი → სატესტო გარემო" and it buys within seconds, without you.
5. **Orders.** The bank's home and "შეკვეთები" list what needs you first, then what is under way.
6. **Let the assistant choose.** "არჩევანი აგენტს მივანდო" asks the bank for a broad permission:
   budget, categories, shops, filled in from your standing limits ("პროფილი → AI ასისტენტი"). Set
   the auto-limit below the cart total and the payment becomes an "ask": the chat sends you to the bank,
   where you approve or deny with your key within 10 minutes.
7. **Try to cheat.** Change a product's price while an approval waits: the signed cart no longer matches
   the shop's, so the payment is blocked (`cart_changed`).
8. **Break the bank.** In "პროფილი" switch the test card. "ბანკი უარყოფს": declined, the budget is
   free again. "ბანკი იგვიანებს": the money moves but no reply and no callback come; control finds out
   by asking. "ბანკი დუმს": nothing comes and nothing is paid; the payment expires and the money is freed.
   Every payment shows "ბანკს გავუგზავნე" first and "გადავიხადე" only after control has asked the bank.
9. **Money back.** On a paid order, "თანხის დაბრუნება" sends a refund signed with your key. The bank's
   answer decides: only a confirmed refund returns to the budget.
10. **Pull the plug.** "შეკვეთის გაუქმება" (asks once more) revokes the mandate: every further payment
   is blocked, and a waiting price watch stops.
11. **Check the record.** The audit log's hash chain is verified live; the browser remembers the last
    hash it saw, so a rewritten log is noticed.

## Architecture

```
 browser (user key, WebCrypto) ──► control :47800 UI API ─┐
                                                         ├─ policy engine (pure decide())
 agent :8003 (agent key) ───────► control :8100  agent API┤  firewall · approvals · audit log
        │ LLM API (internet)                             │  payment adapters · SSE
        ▼                                                ▼
   agentnet                                merchant network (internal, no internet)
                                           ├─ shops :8001   MCP: /tsignebi /teqnika /sakhli /marketi /sporti
                                           └─ payment :8002 mock bank, TBC E-Commerce shape
                                              (create → callback → status → cancel)
```

| Service | Folder | What it does |
|---|---|---|
| control | `services/control` | Mandate registry, firewall, policy engine, approvals, payments, audit log, SSE |
| shops | `services/shops` | Five mock Georgian shops (books, electronics, home, supermarket, sport) as MCP servers with JSON catalogs |
| payment | `services/payment` | Mock bank with TBC E-Commerce's paths and fields: access token, create, callback, status, cancel (refund). Test tokens: `tok_ok`, `tok_declined`, `tok_timeout`, `tok_expired` |
| agent | `services/agent` | Tool-calling loop; its only tools are control's agent API |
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
cd services/control && pip install -e ".[dev]" && pytest     # 272: policy, mandates, firewall, payments, service, API
cd services/shops   && pip install -e ".[dev]" && pytest     # 9: MCP tools over the real SDK
cd services/payment && pip install -e ".[dev]" && pytest     # 8: create, callback, status, cancel
cd services/agent   && pip install -e ".[dev]" && pytest     # 15: signing, loop, fake LLM servers

# end to end: all services as real processes + Chrome (needs the four services' deps,
# `pip install playwright`, Chrome, and `npm ci` in services/web)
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
| Shops | **Mock**: five invented Georgian shops, JSON catalogs served over real MCP (SDK 2.3.0) |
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
