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

1. **Sign a mandate.** The page creates your key in the browser and registers it. Keep the defaults and
   press "ხელმოწერა და გაშვება". The agent starts shopping; every step appears under "რა ხდება ახლა".
2. **Watch the firewall.** Both shops serve hostile products (instructions in Georgian, English and
   Russian, hidden characters, HTML comments, links, base64). They land in "ფაირვოლის კარანტინი";
   the agent never sees them.
3. **Approve.** Set the auto-limit below the cart total (e.g. 20 ₾). The payment becomes an "ask";
   approve or deny it with your key within 10 minutes.
4. **Try to cheat.** In "სატესტო გარემო", change a product's price while the agent is shopping: the
   signed cart no longer matches the shop's, so the payment is blocked (`cart_changed`).
5. **Break the bank.** Switch the test card to "ბანკი უარყოფს" or "ბანკი იგვიანებს". A timeout keeps
   the money reserved until a status query confirms what really happened.
6. **Pull the plug.** "გაუქმება" revokes the mandate: every further payment is blocked.
7. **Check the record.** The audit log's hash chain is verified live; the browser remembers the last
   hash it saw, so a rewritten log is noticed.

## Architecture

```
 browser (user key, WebCrypto) ──► control :47800 UI API ─┐
                                                         ├─ policy engine (pure decide())
 agent :8003 (agent key) ───────► control :8100  agent API┤  firewall · approvals · audit log
        │ LLM API (internet)                             │  payment adapters · SSE
        ▼                                                ▼
   agentnet                                merchant network (internal, no internet)
                                           ├─ shops :8001   MCP: /tsignebi/mcp, /teqnika/mcp
                                           └─ payment :8002 mock gateway (or Flitt test mode)
```

| Service | Folder | What it does |
|---|---|---|
| control | `services/control` | Mandate registry, firewall, policy engine, approvals, payments, audit log, SSE |
| shops | `services/shops` | Two mock Georgian shops as MCP servers with JSON catalogs |
| payment | `services/payment` | Mock gateway: `tok_ok`, `tok_declined`, `tok_timeout` |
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
| 4 | Every line's category allowed | block `category_not_allowed` |
| 4a | Payment method allowed | block `payment_method_not_allowed` |
| 5 | Currency matches | block `currency_mismatch` |
| 6 | Signed cart equals the checkout control fetched itself | block `cart_changed` |
| 7 | `spent + total ≤ budget_total` | block `budget_exceeded` |
| 8 | Credit and `credit_requires_human` | ask `credit_requires_human` |
| 9 | `total > auto_limit_per_purchase` | ask `over_auto_limit` |
| 10 | Otherwise | allow `within_mandate` |

## Tests

283 tests in five layers.

```bash
# unit tests, per service (Python 3.12+)
cd services/control && pip install -e ".[dev]" && pytest     # 237: policy, mandates, firewall, payments, service, API
cd services/shops   && pip install -e ".[dev]" && pytest     # 7: MCP tools over the real SDK
cd services/payment && pip install -e ".[dev]" && pytest     # 7: gateway behaviour and signatures
cd services/agent   && pip install -e ".[dev]" && pytest     # 9: signing, loop, fake LLM servers

# end to end: all services as real processes + Chrome (needs the four services' deps,
# `pip install playwright`, Chrome, and `npm ci` in services/web)
cd e2e && pytest test_e2e.py test_browser.py                 # 18

# the real Compose networks, attacked from inside the agent container
MANDATURI_COMPOSE_E2E=1 pytest e2e/test_compose.py            # 5
```

Inside Docker: `docker compose run --rm control pytest` (likewise for shops, payment, agent).

## Real vs mock

| Part | Status |
|---|---|
| Mandate and approval signatures (ES256 JWT, `cnf` key binding) | **Real** cryptography. The user's key is generated in the browser and never leaves it |
| Mandate format | Imitates AP2 v0.2 open/closed mandates with plain JWTs (not SD-JWT); `allowed_categories`, `credit_requires_human` and revocation are our extensions |
| Policy engine, firewall, approvals, audit log | **Real**: they decide on real signatures, real carts and real amounts |
| Network isolation | **Real** Docker networks; attacked from inside the agent container in tests |
| Shops | **Mock**: two invented Georgian shops, JSON catalogs served over real MCP (SDK 2.3.0) |
| Payment, default | **Mock** gateway with test tokens. No real money, no card data |
| Payment, Flitt | **Test mode** only (public test merchant 1549901 is enforced in code). Implemented from Flitt's docs and tested against a simulation; the live sandbox call has not been made from the build environment |
| Agent | **Real** tool-calling loop. With an API key a real model plans; without one, a deterministic scripted shopper |
| User accounts | **Mock**: one demo user, `demo-user`; first key registered is trusted |

## Layout

```
docker-compose.yml   .env.example   DECISIONS.md
services/control     app/{policy,mandates,models,firewall,service,api,store,audit,payments/…}.py
services/shops       app/server.py, app/catalogs/*.json
services/payment     app/server.py
services/agent       app/{main,runner,tools,llm,signing}.py
services/web         src/{App.tsx, components/, lib/}
e2e/                 stack.py, test_e2e.py, test_browser.py, test_compose.py, compose.isolation.yml
```
