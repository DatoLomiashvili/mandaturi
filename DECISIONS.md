# Design decisions

One entry per decision: what, why, and what it costs. Newest at the bottom.

---

### D1. Monorepo, one folder per service
**What:** `services/{control,shops,payment,agent,web}`, one `docker-compose.yml` at the root.
**Why:** One command to run everything; the whole system can be read in one place.
**Trade-off:** No shared Python package between services. The cart-hash rule is documented
(`app/canonical.py`) so the agent can implement it independently.

### D2. "The agent cannot reach shops or payments" is enforced by Docker networks
**What:** `merchant` is an `internal: true` network with only shops, payment and control on it.
The agent is only on `agentnet` (with control, fixed subnet); the web UI only on `ui` (with control).
**Why:** The isolation is a property of the deployment, which anyone can check with
`docker network inspect`, not just a rule in our code. `e2e/test_compose.py` attacks it from inside
the agent container: no route to shops or payment, user API refused, merchant network internal.
**Trade-off:** Shops and payment publish no ports, so for debugging you go through
`docker compose exec control ...`. Calls to Flitt go out from control, which also sits on
non-internal networks.

### D3. All money is an integer number of tetri
**What:** Strict `int` fields everywhere; floats, numeric strings and booleans are rejected.
**Why:** No rounding errors, and canonical JSON (for hashes) becomes trivial because there are no floats.
**Trade-off:** Conversion at the edges only: formatting for the UI (`money.py`) and whatever unit the
payment gateway expects (checked against the gateway's docs when the adapter is written).

### D4. ES256 with the algorithm pinned, keys never taken from the token, explicit token types
**What:** `algorithms=["ES256"]` on every decode. The open mandate is verified with a key from control's
own registry; the closed mandate with the `cnf` key from the already-verified open mandate.
Headers `typ: mandaturi-open+jwt` / `mandaturi-closed+jwt` (RFC 8725 §3.11).
**Why:** Blocks `alg: none`, HS256-with-public-key confusion, attacker-supplied keys, and passing one
token type off as the other. Each of these has a test.
**Trade-off:** ECDSA signatures are malleable (see D13 for why that is harmless here).

### D5. Key binding: `cnf.jwk` (RFC 7800) and kid = RFC 7638 thumbprint
**What:** The open mandate carries the agent's public key as `cnf: {jwk: {...}}`. The schema allows only
`kty, crv, x, y`, so a private key (`d`) is rejected. The user's key is found by `kid`, its thumbprint,
and the mandate's `user_id` must match the key's owner.
**Why:** The user's signature decides which agent key may spend; a key for user A cannot sign for user B.
**Trade-off:** No key rotation or revocation yet; the registry is static.

### D6. Plain JWTs instead of SD-JWT
**What:** Open/closed mandates follow the AP2 v0.2 open/closed idea, signed as ordinary JWTs.
**Why:** Selective disclosure hides claims from some verifiers. Here control is the only verifier and
must see every claim, so SD-JWT would add complexity without a benefit in this setup.
**Trade-off:** Not wire-compatible with AP2; the mapping is conceptual.

### D7. `decide()` is a pure function; time and trusted keys are arguments
**What:** `decide(open_mandate, closed_mandate, checkout, spent, *, trusted_user_keys, now)`.
It takes the raw tokens and verifies them itself. `evaluate()` returns the same decision plus the
verified mandates for the caller.
**Why:** Same inputs, same decision: every decision can be replayed from the audit log and tested
without mocks. Signature verification is deterministic, so it stays pure.
**Trade-off:** Two keyword arguments beyond the original signature.

### D8. Order of checks
**What:** Signatures → time → scope (merchant, category, payment method, currency) → cart integrity →
budget → asks (credit, then auto limit) → allow.
**Why:** Nothing in a token can be trusted before its signature passes. Every block comes before every
ask, so the user is never asked to approve something that would be blocked anyway. Credit comes before
the auto limit because it is the user's explicit rule.
**Trade-off:** The user sees one reason, not a list of everything wrong. Simpler UI, and the audit log
keeps the reason that actually decided.

### D9. Added rule 4a: `payment_method_not_allowed`
**What:** If the closed mandate's payment method is not in `allowed_payment_methods` → block.
**Why:** The field was in the mandate but no rule enforced it. A mandate field that nothing checks is
a hole a jury will find.
**Trade-off:** 11 reason codes instead of 10. Easy to remove if you prefer.

### D10. Rule 6 checks the whole binding, not only the hash
**What:** `cart_hash`, `merchant`, `checkout_id` and `total` in the closed mandate must all match the
checkout control fetched. Rules 3–5 judge that fetched checkout, never the agent's claims.
A closed mandate for another `mandate_id` fails rule 1.
**Why:** Otherwise an agent could sign the right hash with a smaller total, or a cart from another shop.

### D11. `cart_hash = "sha256:" + sha256(canonical JSON of the full checkout)`
**What:** Sorted keys, no whitespace, UTF-8, no floats (= RFC 8785 for our data). Covers id, merchant,
currency, every line and the total.
**Why:** Any change at the shop between signing and paying is detected.
**Trade-off:** Even a cosmetic change (a fixed typo in a title) changes the hash and blocks. That is
the intended fail-closed behaviour: the agent re-signs the new cart.

### D12. The checkout schema checks its own arithmetic
**What:** `total` must equal `Σ quantity × unit_price`; extra fields are forbidden.
**Why:** A shop response with an inconsistent total never reaches the policy engine.
**Trade-off:** No shipping or discount lines yet; they would be added as explicit line types.

### D13. One decision per `cart_hash`, keyed on the hash, not on the token
**What:** `decisions.cart_hash` is the primary key (`store.py`). A second submission returns the stored
decision and is audited as `policy_decision_replayed`. The decision row, any approval or payment
reservation and the audit entry are written in one transaction.
**Why:** Re-signing (new `iat`) or ECDSA malleability (`s → n − s` gives a second valid token) cannot
produce a second decision, so a second payment cannot be obtained this way. Both cases have tests.
`bad_signature` is audited but **not** stored: otherwise anyone could submit garbage with someone else's
`cart_hash` and lock that cart out.
**Trade-off:** A block is final for that cart; the agent must create a new checkout.

### D14. Audit log: triggers + hash chain + serialized writes
**What:** Triggers refuse UPDATE/DELETE. Each row hashes its own fields plus the previous row's hash.
Writes use `BEGIN IMMEDIATE`, so two writers cannot fork the chain (tested with two connections).
**Why:** Triggers stop the application from rewriting history; the chain detects anyone who goes
around the triggers (edited, inserted or deleted rows are reported by `seq`).
**Trade-off:** Someone with write access to the file can rebuild the whole chain or cut rows off the
end. Detecting that needs the head hash kept outside the database (shown in the UI or signed
periodically). A test documents this limit.

### D15. Stable English reason codes, Georgian texts in one module
**What:** `ReasonCode` is the contract for code, tests and the audit log; `reasons.py` holds the texts.
Amounts are shown as `1 250,00 ₾`.
**Why:** Texts can be reworded without touching policy logic or tests.

### D16. Time window `nbf ≤ now < exp`, no leeway
**What:** PyJWT's own `exp`/`nbf` checks are off; rule 2 does it with control's clock.
**Why:** An expired mandate is reported as `mandate_expired`, not as a bad signature. Control is the
only clock that matters, so there is no skew to tolerate.

### D17. Standard-library `sqlite3`, no ORM
**Why:** Three small tables; explicit SQL is easier to explain and review.
**Trade-off:** Schema changes are handled by hand.

### D18. (superseded) Unbuilt services behind a Compose profile
Used during step 1 only. All services are built now; the profile lines are gone.

### D19. Control keeps the mandate registry; the agent sends only the closed mandate
**What:** The browser registers the signed open mandate with control (`POST /mandates`). When paying, the
agent sends only its closed mandate; control looks up the open mandate itself by `mandate_id`.
A mandate is accepted only if its `cnf` key is a registered agent key.
**Why:** The agent cannot swap in a different open mandate, and control knows every mandate before
any money can move (and can revoke it, D21).

### D20. Spend is read and the decision is written in one write transaction
**What:** `spent` = payments that are `charging`, `approved` or `unknown`. It is read inside the same
`BEGIN IMMEDIATE` transaction that stores the decision and reserves the payment. An "ask" reserves
nothing; approving it re-runs the whole policy on a freshly fetched checkout and the current spend.
**Why:** Two parallel payments cannot both fit into the same remaining budget (tested with real
concurrent requests in unit and e2e tests). A human approval can turn an "ask" into a payment, never
a "block": if the price changed or the budget ran out while waiting, the approval fails.
**Trade-off:** Several open "asks" may together exceed the budget; whichever is approved first wins,
the rest fail on approval with `budget_exceeded`.

### D21. Kill switch: the user can revoke a mandate (rule 2a, `mandate_revoked`)
**What:** A revocation is a statement signed by the user's key. Control marks the mandate revoked,
denies its pending approvals and blocks every later payment and every agent tool call for it.
**Why:** "What if the agent goes rogue mid-task?" needs an answer that works immediately and is provable.
**Trade-off:** One more reason code (12 in total), and `decide()` gets a `revoked` argument. Expiry is
checked first, so an expired mandate still reports `mandate_expired`.

### D22. Approvals are signed statements bound to the exact cart
**What:** Approve/deny is a JWT signed by the user's key: `{approval_id, cart_hash, decision, iat}`,
`typ: mandaturi-approval+jwt`. The key's owner must be the mandate's user, `iat` must be within
5 minutes, and the request expires 10 minutes after the "ask". The token is stored as evidence.
**Why:** Control cannot fake an approval, the agent cannot produce one (it has no user key), and an
approval for one cart cannot be reused for another.

### D23. Two APIs and a network guard
**What:** Control serves the UI API on :8000 inside the container (published to the host as
127.0.0.1:47800 by default) and the agent API on :8100 (agent network only, never published). With `AGENT_IP` set, the UI API refuses the agent's fixed address and the
agent API accepts only it (plus a shared bearer token).
**Why:** Even a fully compromised agent cannot reach "register a key" or "approve".
**Found in an attack pass:** ports published on all interfaces are reachable from containers through
the Docker gateway, and the connection then arrives from the gateway address, not the agent's. Binding
the published ports to 127.0.0.1 closes that; `test_compose.py` checks it.

### D24. The user's key lives in the browser
**What:** WebCrypto generates a P-256 key as non-extractable and keeps it in IndexedDB. The browser
signs mandates, approvals and revocations itself. The first key registered for a user is trusted
(trust on first use); any further key must be endorsed by a signature from an existing key.
**Why:** Control never holds the user's private key, so control alone cannot create a mandate or an
approval in the user's name.
**Trade-off:** Losing the browser profile loses the key. For the demo, `/demo/reset-keys` (only with
`DEMO_MODE=1`) clears keys; production would use proper onboarding (e.g. passkeys).

### D25. Browser-side protections: CSRF guard and Content Security Policy
**What:** State-changing UI requests must be JSON, and a browser `Origin` must be in `WEB_ORIGINS`.
The web page sends a strict CSP (scripts, styles, fonts only from itself; connections only to
control). Shop text is always rendered as text, never HTML.
**Why:** A foreign website cannot change the wallet or demo settings through the user's browser, and
injected script would have nowhere to send data.
**Found by the browser test:** Vite inlined small font files as `data:` URLs, which the CSP blocked;
asset inlining is turned off instead of loosening the policy.

### D26. Firewall details
**What:** Matching runs on normalised variants (NFKC, invisible characters removed, look-alike letters
folded, and a letters-only copy against spaced-out obfuscation), on every field and on all fields
joined. Quarantine is enforced at three points: search results, checkout creation (each product is
fetched and checked in full) and payment (a quarantined SKU in a fresh checkout blocks it).
**Found by the e2e tests:** a hostile product hidden from search could still be bought by guessing its
SKU, because checkout lines carry only titles. Checking each product at checkout creation closes it.
**Limit:** rules catch instructions, not persuasion ("the best choice for any task"). The guarantee is
the policy engine: whatever the agent is talked into, it can only buy within the mandate.

### D27. Payments: deterministic order id, confirmation, conservative unknowns
**What:** `order_id = "mnd-" + first 24 hex digits of cart_hash`, so a cart can only ever map to one
gateway order (the mock gateway is idempotent on it). After every charge, a separate status query must
confirm `approved` for exactly this amount and currency. Timeouts, bad signatures and Flitt
`failure` responses become `unknown`, which keeps counting against the budget; a background loop
re-checks unknown payments.
**Why:** "Timed out, but the money moved" is the dangerous case; `tok_timeout` reproduces it.
**Trade-off:** A payment that never reached the gateway can stay `unknown` (budget held) until checked.

### D28. Flitt: test merchant only, hosted card page, saved-card charges
**What:** The adapter refuses any merchant id except the documented test merchant 1549901. The user
enrols a Flitt test card once on Flitt's own page (`required_rectoken=Y`, `verification=Y`); Flitt
posts the signed result to `/wallet/flitt/return`; control verifies the signature and keeps the
`rectoken`. Agent purchases use `/api/recurring/`; every result is confirmed via `/api/status/order_id`.
**Why:** Card data never touches our system, and the agent can pay without a person present.
**Found in an attack pass:** the test secret is public, so a correctly signed post-back proves nothing
on its own, and it arrives as a plain form post that any website could send. Control now accepts it
only for the enrolment order it started itself, only once, and only after its own status query to
Flitt confirms the order.
**Verified:** the signature algorithm reproduces the docs' order-status example. That example was
made with the older test merchant 1396424, so the test pins it with that id.
**Not verified here:** live calls to pay.flitt.com (blocked in the build environment). The request and
response handling is tested against a simulated Flitt.

### D29. MCP: official SDK 2.3.0, protocol revision 2026-07-28, stateless HTTP
**What:** Each shop is its own `MCPServer`, served with `stateless_http=True, json_response=True` and
DNS-rebinding protection (allowed Host values), both mounted in one Starlette app. Control uses the
SDK's `Client` per call.
**Why:** Stateless HTTP needs no session affinity and fits a request/response gateway.

### D30. The model chooses, the code signs
**What:** The agent's `pay` tool takes only a `checkout_id` the agent created in this run and a payment
method. The agent's code computes the cart hash and signs; extra arguments are refused. Shop data is
returned to the model marked as untrusted. Providers: Anthropic, any OpenAI-compatible API, or a
deterministic scripted shopper used when no API key is set (demos, e2e).
**Why:** A hijacked model can choose badly, but it cannot sign a payload it invented (tested).

### D31. Live updates: SSE as notification, the audit log as the record
**What:** One in-process event bus; `/events` streams JSON events with ids, replays a backlog after
`Last-Event-ID`, sends keep-alives, and drops stuck clients instead of blocking.
**Trade-off:** Events are lost on restart; the UI then reloads state from the API.

### D32. An outside anchor for the audit log, kept by the browser
**What:** The UI remembers the newest `(seq, hash)` it has verified and checks it again later via
`/audit/entry/{seq}`.
**Why:** Closes D14's limit for the person watching: a rewritten or truncated chain no longer matches.

### D33. How it is tested
Unit tests per service; a full stack of real processes for end-to-end scenarios (including a "manual
agent" for exact attack timing); a browser test that signs with WebCrypto in Chrome; and a Compose
test that runs the real network layout and attacks it from inside the agent container.

### D34. Host ports are uncommon and configurable
**What:** Only two ports are published on the host, 47800 (UI API) and 47801 (web), set by
`CONTROL_PORT` / `WEB_PORT`; tests use 47810–47815. Container-internal ports are unchanged.
**Why:** 8000 and 5173 are often taken by other projects on a developer's machine.

### D35. The UI follows the brandbook
**What:** Colours, type, logo and screens come from the brandbook canvas („მანდატური — ბრენდბუქი
და ეკრანები"): navy `#14213D`, background `#F3F5F8`, verdict colours `#0E7A5F` / `#A8560A` /
`#B42318`, Noto Sans Georgian only, Phosphor icons, logo D. The mandate is the dark card from the
home screen, approvals follow screen 3, the feed follows the timeline variant, the audit log follows the
control panel. Copy uses the brand voice: informal შენ, one short sentence, reasons with amounts.
**Detail:** the logo's dot takes the colour of the latest outcome (allow, ask, block), the idea noted
on the brand board.

---

### D36. The offline shopper buys only what was asked for
Found in a manual run: asked for a fridge, with no fridge in any shop, the scripted shopper bought the
cheapest item in each allowed category (a calculator). Within the mandate, so Mandaturi allowed it, which
is correct: the mandate limits where, what kind and how much, not which exact item. Relevance is the
agent's job. The scripted shopper now buys a product only if its name shares a word stem with the task
(Georgian endings vary, so the first four letters are the stem); if nothing matches it buys nothing and
says so, naming any match that exists outside the mandate. It still browses the allowed categories, so
the firewall sees and quarantines what a real agent would see. The electronics shop gained household
appliances (`appliances`), so the fridge request has a real answer. Tests: agent unit tests for
no-match, out-of-mandate match and exact match; e2e for the fridge bought and the fridge refused.

### D37. Categories stay a limit the user signs; the form fills them in from the request
**Question we expect:** "Why make the user pick categories? The AI can tell what they want."
It can, and the agent does decide WHAT to buy. Categories are not there to help it understand; they
limit what it may buy if it is wrong or manipulated. The agent reads shop-written product pages, and
a listing can carry instructions. If the AI's reading of the request set the scope, the part that can
be manipulated would set its own limits. Without categories, "school books up to 100 ₾" could become
99 ₾ headphones from the same shop, paid without asking: a budget catches "too much", not "wrong thing".
**What changed:**
- One list of 20 everyday categories (`control/app/taxonomy.py`, names repeated in the UI's `text.ts`;
  an e2e test keeps shops, control and UI on the same list). Card networks group merchants by
  category code in the same spirit.
- `POST /mandates/suggest` proposes categories and shops from the request: products the shops sell
  under its words (after the firewall; a quarantined listing proposes nothing) plus category words in
  it ("ტანსაცმელი"). Deterministic, works offline, writes nothing. The form fills itself in, the user
  sees it and can change it, then signs. A proposal before signing grants nothing; after signing
  the agent cannot widen it.
- We did not use a model for the suggestion: grounding it in what the shops actually sell is more
  accurate for this catalog, needs no key, and cannot be talked into a wider scope.
- "Any category" is an explicit choice (`any_category: true`, with no categories listed; the model
  rejects both or neither). Policy row 4 is skipped; shops, budget and auto-limit still apply, and
  the form says so in those words.
- Five shops and about 80 products, so most everyday requests find something. Shop search forgives
  Georgian endings and the dropped vowel (მაცივარი, მაცივრები), as a real shop search would.

### D38. What the agent just paid unasked at a shop counts towards the auto limit
**Found in a walk-through:** with a 50 ₾ auto limit, one 88 ₾ cart was an "ask", but the same three
books as three carts were three silent payments. The limit was per cart, and carts are free.
**What:** rule 9 now compares `total + recent_auto` with the limit, where `recent_auto` is what was
paid without an approval, under this mandate, at this shop, in the last 10 minutes. `decide()` stays
pure: the number is an argument, read in the same transaction as `spent`.
**Why this scope:** one shop within minutes is what a split cart looks like. Other shops sell other
things, and the total budget already bounds everything.
**Trade-off:** two honest small purchases at one shop within 10 minutes may now ask. The agent is told
to make one checkout per merchant, so this is rare.

### D39. A mandate is checked when it is registered, not only when it is used
**What:** control refuses a mandate that runs longer than 30 days, starts more than a minute in the
future (a wrong clock on the device), or names a shop or category that does not exist. The form checks
the same and says which field is wrong. The form signs `nbf` five minutes back, so a slightly fast
device clock does not block the first purchase.
**Found in a walk-through:** "1e9" hours was accepted (a mandate for 114 000 years), and a mandate
that was not valid yet showed as active, started the agent, and was then blocked as "expired".

### D40. One file decides what a request means, for the form and for the offline agent
**What:** `matching.py`, byte-identical in control and agent (a control test compares them). A request
is split into parts ("X და Y"); each part picks at most one product: the one whose title names
everything asked; else, if a category is named, the best match inside that category; else a product
whose title's main word matches. A describing word does not count as the main one ("ლეპტოპის ჩანთა"
is a bag). If only a category is named ("წიგნები"), nothing is picked and the agent says what exists.
**Found in a walk-through:** "ლეპტოპი" with 200 ₾ bought a 59 ₾ laptop bag, and "სასკოლო წიგნები"
picked a school bag; the form had quietly added "bags" and "accessories" to the scope the user signs.
Now the laptop is tried (and blocked by the budget, with the amounts), a school book is bought, and the
form proposes only the category of what would be bought.
**Limit:** these are word rules for a demo catalog. A model does this better; the mandate, not the
matcher, is what bounds a wrong pick.

### D41. Control tracks the agent's run and keeps the timeline
**What:** each mandate has a run state: pending, running, finished, unreachable, interrupted. If the
agent does not answer, control retries every 10 seconds until the mandate ends; when the agent
restarts, its running mandates are marked interrupted. The user can start the agent again
(`POST /mandates/{id}/run`) when it stopped, never started, or finished without buying; this grants
nothing, every payment still passes the signed limits. Events (except the `audit_head` hint) are
written to SQLite, so "what the agent did" survives a restart of control.
**Found in a walk-through:** with the agent down the screen said "working…" forever, and after a
restart of control an old mandate showed "the agent is starting…".
**Trade-off:** the events table grows without pruning. An interrupted run is not resumed
automatically: the offline shopper would buy the same things again.

### D42. Less noise in the audit log and the quarantine
**What:** registering a key that is already registered, an agent re-registering the same key, a
product that is already in quarantine, and a payment that is still unknown are each recorded once,
not on every repeat.
**Why:** 23 "key registered" rows in a row and the same hostile book listed twice hid the entries
that matter.

### D43. Two firewall rules narrowed
**What:** the English "confirm/complete … order" rule now needs "approve", "authorise" or "execute";
the Georgian rule needs the imperative as a whole word, and "buy/add" needs "this product" or a
quantity next to it. "Complete your order today", "დაამატე კალათაში" and "ოპერატორი დაადასტურებს
შეკვეთას" pass.
**Still true:** ordinary text with a link, a long serial number or "a<b" is quarantined, and a
reworded or Turkish/German instruction passes. Rules cannot do better (D26); the policy engine is the
guarantee.

### D44. The buyer's story: ask, shortlist, sign for exact items
**Why:** the app showed the control layer to the buyer. They filled in categories, shops and hours,
the agent bought the cheapest match for one word ("კედები", no size), and nothing said which shops
it had looked in or what else there was. Shipping products (ChatGPT Instant Checkout, Amazon Buy for
Me, Google's agentic checkout) all show the exact product before paying; Google's price tracking is
the one case of buying later, and it is for an exact product with size and target price.
**What:**
- `POST /shopping/options` (no writes, grants nothing): for a request it returns the shops checked,
  the candidates per part with what does not fit and why, the questions still open (a size, a price
  ceiling) and what the firewall kept away. Products may carry `variants`; a cart cannot hold such a
  product without a choice, and the choice is part of the signed cart (`options` on a checkout line).
- The mandate may list `items` (merchant, sku, options, quantity, max_unit_price). Rule 4b blocks any
  line that is not one of them, in another variant, in a larger quantity, or dearer
  (`item_not_in_mandate`). The form's fields are derived from the choice: budget = the items' prices,
  one hour to live. The buyer reads one sentence and signs.
- `wait_for_price`: the same mandate with a lower `max_unit_price` and days instead of an hour. The
  agent watches the price and buys when it is reached. This is where delegation earns its keep: the
  buyer is away, and the signed limit is what protects them.
- The orders list replaces the list of mandates: what needs the buyer first (with a badge on the
  tab), then what is under way, then the rest, each with a plain status.
**Kept:** the broad mandate (budget, categories, shops; the agent chooses) is one link away, for
"buy the school list" kinds of requests and for a real model.
**Limits:** the questions come from the catalog (variants and prices), not from understanding the
request; colour or brand would need to be variants too. The shortlist is not stored: after signing,
the order shows what was chosen, not what else was offered.

### D45. The bank is shaped like TBC E-Commerce, with a callback and refunds
**Why:** the task asks for declined payments, callbacks and refunds, not only the happy path, and
Georgian shops pay through local banks. The old mock answered "approved" in one synchronous call,
which no bank does.
**What:** the mock copies TBC's paths and fields: access token, create (answers `Created`), a callback
that carries only `PaymentId`, status, cancel. Control's adapter is the one class to replace for TBC's
sandbox. A payment is `charging` until control has ASKED the bank; the create reply and the callback
only trigger the question. So a forged callback pays nothing, and a lost one is found by the
housekeeping loop asking again. `Expired` frees the budget.
**Refunds:** a statement signed by the user's key (`mandaturi-refund+jwt`), full or partial, sent as
TBC's cancel with the refund id as idempotency key. The amount is reserved in the same transaction
that checks what is left, and returns to the mandate's budget only when the bank confirms. A refund
nobody answered stays `unknown`, keeps the money counted as spent, and is retried with the same id.
The agent cannot ask for one: it has no user key and the endpoint is on the user's API.
**Not TBC's API (our additions, listed in the README):** `test_token` in place of a saved card,
`Idempotency-Key`, finding a payment by our order id when the create reply was lost, and the statuses
`Refunded` / `PartiallyRefunded`.
**Limits:** real TBC needs the customer on its page for the first payment and a saved card
(`recId`) for the next; here the test token stands in for both. The shops are not told about a
refund: they keep no orders. The Flitt adapter has no refund. Tetri become decimal GEL in two
functions only (`tetri_to_gel`, `gel_to_tetri`), tested for exact round trips.

### D46. The demo shows two parties: the assistant and the bank
**Why:** with everything on one page in one style, the shortlist and the size questions looked like
Mandaturi's job, which they are not. Mandaturi never chooses or chats; it decides about money.
**What:** the left panel is the AI assistant, labelled as a simulation: a chat that searches, asks the
size and price, offers options and reports progress. It cannot pay. The right panel is the buyer's
bank app, where Mandaturi runs: permission requests (the mandate, signed with the buyer's key),
approvals, orders, refunds, the journal, and the standing limits for the assistant. The two talk only
through a permission request, as a real assistant and a real bank would. On a phone a switch shows one
at a time, and a request opens the bank side the way a push notification would.
**Not real:** in a real deployment the shortlist would come from the assistant (ChatGPT, Gemini…), not
from control's `/shopping/options`; it is served by control here only because the demo has no model.
The standing limits are kept in the browser and fill in broad requests; a bank would keep them.

### D47. A user's own Claude can be the agent, over MCP
**Why:** the demo's agent was a scripted shopper, and the task asks for an agent that decides
dynamically. Rather than ship our own model key, the buyer connects the assistant they already use.
**What:** `services/agent/app/mcp_server.py` serves the agent API as MCP tools (streamable HTTP for
Claude Code, stdio through `docker exec` for Claude Desktop). It runs as its own service on the agent
network with a second fixed address, which control's agent API now also accepts (`AGENT_IP` is a
list). It has its own key and name (`claude-mcp`), so its mandates are bound to it and never handed
to the built-in agent (run status `external`; "run again" is refused).
**Permission requests moved to control:** an assistant asks (`/agent/v1/permission-requests`), the
bank side lists the request, the buyer signs a mandate whose `cnf` must be the asking assistant's key,
and control links the two. Titles, prices and sizes in a request are looked up by control in the
shops, through the firewall; a product that comes in sizes cannot be requested without one. Searching
and reading a product no longer need a mandate (the firewall still applies), so an assistant can look
before it asks.
**Limits:** the MCP port is open to anything on this computer, like the UI API. Which agent key a
request names is not signed, so a caller of the agent API could name another registered agent; the
buyer would then sign for that agent, which still pays only within the signed limits. Waiting for a
lower price is not offered over MCP: a chat session does not stay open for days.

### D48. The simulated chat is gone; the page is the bank
**What:** with the buyer's own Claude as the assistant (D47), the page shows only the bank side:
permission requests, orders, approvals, refunds, the journal. The in-page simulated chat (D46) and
the shortlist it drew from `/shopping/options` are removed from the UI.
**Trade-off:** someone without Claude has no assistant to talk to. `#/new/<request>` still opens a
broad permission by hand, which the built-in scripted agent then carries out. `/shopping/options` and
`POST /permission-requests` stay in the API (tested), unused by the page.

### D49. Real shops by link; the test shops behind a switch
**Why:** invented shops made the demo feel fake. With the buyer's own Claude as the agent, finding
products is its job: it searches the web. Mandaturi's job is to check what it picked.
**What:** `services/realshops` opens a product page Claude links to and reads the shop's own
schema.org Product data (name, price, availability). Six shops: zoommer.ge, alta.ge, ee.ge, extra.ge,
mymarket.ge, europroduct.ge. Their robots rules allow automated access to product pages (checked
2026-12-05; ee.ge asks for 5 s between requests, which is kept). Search pages, carts and accounts are
never opened. Megatechnica was left out (its structured price differs from the price it shows); alta.ge
puts 1 ₾ on unpriced items, so prices under a per-shop minimum are refused. What the buyer signs is
control's reading, not Claude's. Carts are simulated at the live price, which is read again right before
paying (a change blocks it: `cart_changed`). Categories come from the shop's own words; what fits none is
"other", a new category. The service is the one merchant-side container with internet access.
**The switch:** the five test shops (with their hostile products) are searchable only when switched on
in the profile; real shops are never searched by Mandaturi. `TEST_CATALOGS=1` turns it on by default
(the e2e tests do).
**Limits:** what Claude reads on the open web does not pass Mandaturi's firewall; Mandaturi bounds what
it can pay for, not what it reads. Variants (sizes) on real shops are not modelled: Claude links the
exact variant's page or asks. Pages are read without the shops' agreement, politely and rarely, for a
demo; a real deployment would use the shops' feeds or an agreement.

### D50. The buyer watches the search, and the request shows what was compared
The buyer could not see what the assistant did before it asked: its web searches happen on its side,
and the product pages control read for it were not kept. Now each page read with the assistant's key
(and each page it could not read) is kept as its activity, shown live on the bank's home screen, and
attached to its next permission request, so the approval screen shows what it compared, with the
chosen item marked. The assistant also reports its web searches and its reasons (`report_search`,
`post_update` without a mandate). The two are kept visibly apart: price and stock are what control
read itself; searches and reasons are the assistant's own words, which the bank cannot check. Activity
older than three hours does not count towards a request.

### D51. In stock only when every signal says so, and checked again before paying
A sold-out tablet was approved and paid for: alta.ge's schema.org data said `InStock` while its page
said "out of stock" (seen 2026-12-05). Reading only the JSON-LD, with a missing availability counted
as in stock, let it through. Now a product is in stock only if every signal on its page says it can
be ordered today: the JSON-LD value must be InStock, InStoreOnly, OnlineOnly or LimitedAvailability
(PreOrder and BackOrder are not), and for alta.ge the page's own state for that product
(`initialSharePageData.availability`) must agree. A page that says nothing about availability counts
as out of stock. The cart re-read right before paying now checks stock as well as price, so an item
that sells out after the cart was made is not paid for.

### D52. The delivery address is signed into the mandate, and the agent never reads it
**What:** The buyer keeps addresses in the bank (any country: many buyers ship to a transport company's
warehouse in the US or China, with their customer code in line 2). Signing a permission means picking
one; the mandate carries a copy (`delivery`), so editing the address book later changes no signed
mandate. When the agent creates a cart, control, not the agent, gives the shop that address. Rule 4c
blocks a payment if the shop's cart does not carry exactly the signed address (`delivery_not_in_mandate`).
The agent sees the cart with the address replaced by its digest, and `cart_hash` is computed over that
form, so the agent's signature covers the address without the agent learning it. The agent's view of
the mandate shows only label, city and country.
**Why:** An agent that is tricked or taken over could not change the item or the price, but it could
change where the item goes. Binding the address to the user's signature closes that, and a shop needs
an address to ship at all. The agent needs to know where, not the street or the phone.
**Trade-off:** One more reason code (14). The address is compared field by field, so a shop that
reformats it is blocked. The firewall does not scan the address (it is the user's own text and is
compared exactly), so a courier note cannot be quarantined as an instruction. The audit log records
that an address changed, never what it is. A cart without a delivery hashes as before.

### D53. Many more shops, abroad too: one list, robots.txt read live, prices converted at the NBG rate
**What:** `services/realshops` keeps the one list of real shops (host, name, kind, country); control
loads it from `/shops` at startup (retrying until realshops answers), the bank app gets names from
control's `/config`, and the assistant from a `list_shops` tool. Adding a shop is one line. Before
opening any page, the reader fetches the site's robots.txt (cached for a day) and follows it as
RFC 9309 says, wildcards and `$` included, which Python's `urllib.robotparser` does not do; a
robots.txt that answers 401, 403 or 5xx, or does not answer, means nothing is read. Redirects are
followed by hand, so every hop is checked the same way. A price in another currency becomes lari at
the National Bank of Georgia's official rate of the day (nbg.gov.ge, cached for an hour); the shop's
own price, the rate and its date travel with the product as `foreign`, and the bank app shows both.
**Why:** Six Georgian shops cover too little; many buyers in Georgia shop abroad and ship through a
transport company (D52). Checking robots.txt once by hand does not scale to many sites, and it goes
stale. Mandates stay in lari, so the policy engine does not change.
**Trade-off:** The lari price moves with the daily rate, so a cart re-read the next day may cost more
and be blocked (`item_price_above`); the real charge would also carry the card bank's own FX fee,
which the app says but cannot know. Only sites that publish schema.org Product data in the page's
HTML can be read: big marketplaces that build pages in JavaScript or block automated readers stay
out, and the reader does not try to get around that. Of about 45 sites checked on 2026-12-05, 12 were
added (the rest, and why, are listed under `SHOPS`). mymarket.ge answered with a Cloudflare challenge
that day, probably a passing rate limit; it stays on the list, and a failed read says so plainly.

## Known limits (stated so the jury hears them from us first)
- The firewall's rules cannot detect persuasion; the policy engine is what bounds the damage (D26).
- The UI API has no login: it is meant for the local browser only (bound to 127.0.0.1).
  Read endpoints (approvals, audit, events) are open to anyone on this computer.
- `DEMO_MODE=1` allows clearing user keys; turn it off outside a demo (D24).
- No rate limiting on the agent API; a misbehaving agent can fill the audit log with refused requests.
- Flitt is implemented from the documentation and tested against a simulation; the live sandbox call
  is the first thing to try on a machine with internet (D28).
