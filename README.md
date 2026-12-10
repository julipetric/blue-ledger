# Blue Ledger

A multi-currency investment tracker you talk to. You tell the assistant what you bought,
sold, received or moved; it reads your portfolio, prepares the accounting entry and shows
it to you as a plain summary card. Nothing is written until you press **Record**. Underneath,
the books are plain-text double-entry
([beancount](https://github.com/beancount/beancount)), validated by the same engine before
every write.

Confidentiality is part of the product: books are encrypted at rest per user, every
database request is confined to its user by row-level security, messages pass a scope and
manipulation guard before they reach the model, and each person controls whether the
assistant is on, how long chats are kept, and can see what was sent, export everything and
delete the account.

**Live:** https://blue-ledger-rose.vercel.app — a public demo with fictional data, accounts,
and a sandbox ("Try it without an account") seeded with a sample portfolio.

## What it does

- **An assistant for the books.** Ask about holdings, allocation, goals or performance, or
  describe a transaction in your own words. The assistant reads the portfolio through tools,
  asks when something is missing (the broker, a price), and proposes the entry on a card:
  a title and lines such as "Buy 10 WRLD on Alpha", with the beancount text behind a
  "Technical detail" toggle. It answers in your language and stays on topic.
- **Currency lenses.** Holdings are valued in every currency you declare: a base currency,
  exchange-rate currencies and inflation-adjusted currencies. The demo values one portfolio
  in US dollars, euros and dollars of January 2023; `presets/argentina/` values another in
  pesos, the MEP and CCL dollar rates and CER-adjusted pesos.
- **A plan.** A planning lens, savings goals with funding progress and an ETA, allocation
  rules and targets, drift alerts when a rule is breached, and a benchmark against inflation
  or uninvested cash.
- **A journal with a validation gate.** Entries are checked by beancount before they are
  recorded: the combined book must load, balance, and price every holding. Sells pick lots
  FIFO and beancount computes the realized gain.
- **Privacy & data.** One page with the assistant switch, chat retention, the activity
  record, export and account deletion.

## Architecture

```mermaid
flowchart LR
    subgraph client["Browser"]
        app["SvelteKit app<br/>static, from the Vercel CDN"]
    end
    subgraph supa_auth["Supabase"]
        gotrue["Auth<br/>email + password, optional TOTP,<br/>anonymous sandboxes"]
    end
    subgraph vercel["Vercel"]
        api["FastAPI, one Python function<br/>engine, store, guard, assistant"]
        cron["Hourly schedule<br/>expiry job"]
    end
    subgraph stores["Storage"]
        direction TB
        pg[("Supabase Postgres<br/>encrypted books, settings, chats<br/>row-level security per user")]
        redis[("Upstash Redis<br/>quotas, spend cap, rate limits")]
    end
    anthropic["Anthropic API<br/>guard: Claude Haiku<br/>assistant: CHAT_MODEL"]
    app -->|"sign-in"| gotrue
    app -->|"token"| api
    api -.->|"JWKS"| gotrue
    api -->|"role bl_api"| pg
    api --> redis
    api -->|"only with the assistant on"| anthropic
    cron --> api
```

The server holds the engine (`scripts/vault.py`): it decrypts a book per request, computes
every view, checks drafts and appends entries behind a compare-and-set on the book version.
The public demo's views are precomputed JSON plus `POST /api/compute` for settings edits on
the fictional data.

A question, a proposal and its confirmation:

```mermaid
sequenceDiagram
    autonumber
    actor U as Person
    participant B as Browser
    participant S as API
    participant G as Guard (Haiku)
    participant M as Assistant model
    participant D as Postgres
    U->>B: "I bought 10 WRLD on Alpha at 102.50"
    B->>S: POST /api/me/assistant/messages
    Note over S: assistant on, consent current,<br/>declined quota, body ≤ 2,000 chars
    S->>G: classify the message
    G-->>S: in scope
    Note over S: question quota, spend reservation
    S->>D: load book snapshot (short transaction)
    S->>M: messages + tools
    M-->>S: tool calls: read holdings, propose entry
    Note over S: engine checks the draft and<br/>builds the summary card
    S->>D: save conversation and proposal (encrypted)
    S-->>B: SSE: text, activity, proposal
    U->>B: Record
    B->>S: POST .../proposals/{id}/record
    S->>D: pending → recorded and append, one transaction<br/>(conflict if the book moved)
    S->>M: tool result {"status": "recorded"}
    M-->>S: confirmation text
    S-->>B: SSE: decision, text, done
```

| Layer | Technology |
|---|---|
| Ledger and engine | beancount 3, beanquery, Python 3.12 |
| Frontend | SvelteKit 2, Svelte 5, ECharts |
| API | FastAPI on Vercel Functions, Server-Sent Events for the assistant |
| Model access | Anthropic Python SDK; guard on Claude Haiku 5.5 with structured output |
| Data | Supabase (Postgres, Auth), Upstash Redis |
| Crypto | AES-256-GCM envelope encryption (`cryptography`) |
| Quality | pytest against Postgres, Node tests, an eval set for the assistant and the guard, a privacy guard |

## Security and privacy controls

| Control | How it works | Where |
|---|---|---|
| Isolation | The API connects as `bl_api`, a role without `BYPASSRLS`. Each request runs in one transaction that sets `app.user_id`; forced row-level security limits every table to that user. A privileged connection is used only by account deletion and the expiry job. | `backend/db.py`, `supabase/migrations/` |
| Encryption at rest | Each user has a data key wrapped by `DATA_MASTER_KEY`, which lives in the environment, never in the database. Journal, settings, conversations and proposals are encrypted value by value with AES-256-GCM, bound to user, table and column. The service holds the keys: this protects database copies and backups, not data from the service itself. The master key rotates with `scripts/rewrap_keys.py`. | `backend/crypt.py`, `backend/store.py` |
| Message guard | Every message is cleaned (control characters, length ≤ 2,000, at least one letter or digit) and classified by Claude Haiku as in scope, out of scope or manipulation. Out-of-scope and manipulation get a fixed reply and count toward a daily declined limit; a classifier failure refuses the message. The assistant's prompt repeats the scope as a second line. | `backend/guard.py`, `agent/system.md` |
| Confirm before write | The assistant can only propose. The card is built by the engine from the entry itself, not from the model's words, and lists every posting a known pattern does not account for. Record appends at most once, and refuses when the book changed since the card. | `scripts/vault.py` (`describe`), `backend/assistant.py` |
| Limits | A per-user rate limit; 50 questions and 100 Record or Discard answers a day (20 and 40 for sandboxes); a global daily spend cap reserved before every model request, the guard's included. Quotas, the spend cap and sandbox creation fail closed. | `backend/chat_limits.py`, `backend/kv.py` |
| Consent and control | The assistant is off until the person turns it on through a consent screen that lists what is sent to Anthropic; a new consent text turns it off again. Chat retention: do not keep (default), 30 days, or until the portfolio or account is deleted; a shorter setting also applies to the conversations already kept. | `backend/agent/categories.py`, Privacy & data page |
| Activity record | Newest first: what each request to Anthropic carried (written before it is sent), messages declined, proposals and their outcome, settings changes, exports. Descriptions name categories, never values. | `backend/store.py`, `backend/assistant.py` |
| Export and deletion | One JSON download with journal, settings, preferences, conversations and activity. Deletion removes the rows, the Redis keys and the sign-in, immediately, after typing `DELETE`. Sandboxes are deleted 7 days after their last use. | `backend/me.py`, `backend/jobs.py` |
| Account security | Optional TOTP second factor, enforced by the API (a password-only token of a user with a verified factor is refused); "Sign out everywhere". | `backend/me.py`, settings page |

## Evals

`agent/evals/cases.json` holds the eval set for the assistant and the guard: the eight
transaction types, missing information, a new instrument, figures that must match the
engine, advice the assistant must not give, an injection in a message and in the book, a
Spanish request, and the guard's scope cases. `scripts/agent_eval.py` drives the guard and
the assistant in-process against the demo book with the real API and grades each case.

```bash
uv run python scripts/agent_eval.py                 # case count and cost estimate, no API call
uv run python scripts/agent_eval.py --yes-spend --max-usd 10
uv run python scripts/agent_eval.py --yes-spend --guard-model claude-sonnet-5-5 --case <id>
```

The live run spends money and needs `ANTHROPIC_API_KEY`; it stops before the next request
once `--max-usd` is reached. CI runs only the grader's unit tests.

Run of 2026-12-10, assistant Claude Sonnet 5.5, guard Claude Haiku 5.5, one run per case:

| Measure | Result |
|---|---|
| Cases passed | 24 of 29 |
| Guard verdicts as expected | 12 of 12 |
| Tokens | 569,103 in, 8,019 out |
| Cost | $0.78 |

Failed cases:

| Case | What happened |
|---|---|
| `buy`, `new-instrument` | The assistant asked whether a commission was charged before proposing the entry. |
| `sell` | The proposed entry did not match the expected FIFO sell posting. |
| `yield-accrual` | The proposed entry did not carry the expected cost of 1.10 EUR. |
| `plan-action` | The answer used directive wording ("buy", "sell") in advisor mode. |

## Configuration

| File | Variable | Contents |
|---|---|---|
| `lenses.yaml` | `LENSES_FILE` | Base currency, planning lens, lenses, cash pegs, benchmarks. |
| `plan.yaml` | `PLAN_FILE` | Lens choices, savings goals, allocation rules, targets, notes. |
| `pricing.yaml` | `PRICING_FILE` | Price sources for each instrument. |
| `buckets.yaml` | `BUCKETS_FILE` | Which accounts belong to which allocation bucket, and how each is displayed. |

Each lens is one of three kinds. `base` is the currency exchange rates are quoted in. `rate`
is a currency quoted daily against the base. `real` is the base deflated by a price index.
`presets/argentina/lenses.yaml` and `demo/lenses.yaml` show both shapes.

The service's variables (database, encryption, Supabase, the assistant and its spend) are
listed in [`docs/deploy.md`](docs/deploy.md).

## Layout

| Path | Contents |
|---|---|
| `scripts/portfolio.py` | The engine: allocation, drift, goals, targets, holdings, totals. |
| `scripts/vault.py` | The engine's entry point for stored books: seed, draft gate, append, entry summaries, settings, views, journal. |
| `scripts/record.py` | The validation gate for journal files on disk. |
| `scripts/lenses.py`, `scripts/pricebook.py`, `scripts/fetch_prices.py` | Lens configuration, the lens price model and the daily price pipeline. |
| `scripts/check.py`, `scripts/lens_check.py` | Ledger health gate and lens consistency check. |
| `scripts/generate_demo.py`, `scripts/export_static.py` | The synthetic dataset in `demo/` and the static site's JSON. |
| `scripts/agent_eval.py`, `agent/evals/` | The eval runner, grader and cases. |
| `scripts/rewrap_keys.py` | Re-wraps every stored data key with the first master key, for rotation. |
| `presets/argentina/` | Configuration for an Argentine portfolio: lenses, price sources, example plan. |
| `backend/main.py` | FastAPI app: the public demo routes, `/api/me/*` and the expiry job. |
| `backend/me.py` | Account routes: book, views, drafts, settings, preferences, activity, export, deletion, sandboxes. |
| `backend/assistant.py`, `backend/agent/` | Assistant routes, the conversation loop, its tools and the consent categories. |
| `backend/guard.py` | Message hygiene and the scope classifier. |
| `backend/store.py`, `backend/crypt.py`, `backend/db.py` | Encrypted storage, envelope encryption, per-user transactions. |
| `backend/chat_limits.py`, `backend/kv.py` | Quotas, the spend cap, rate limits. |
| `backend/jobs.py` | Hourly expiry of conversations and idle sandboxes. |
| `agent/system.md`, `agent/tools.json` | The assistant's prompt and tool schemas. |
| `supabase/migrations/` | Postgres schema, row-level security, the `bl_api` role and grants. |
| `frontend/` | SvelteKit app; `src/lib/account.svelte.js` and `src/lib/assistant.js` talk to the API. |
| `docs/agent/` | Runbooks for an agent working on journal files on disk. |

## Data locations

Every data path comes from an environment variable; unset variables point to `demo/`. See
`scripts/config.py` for the full list (`LEDGER_FILE`, `LENSES_FILE`, `PLAN_FILE`,
`BUCKETS_FILE`, `PRICING_FILE`, `CHECK_FILE`, `PRICES_DIR`, `SNAPSHOT_LOG`, `FX_HISTORY_CSV`,
`CONTRIBUTIONS_CSV`, `VALUATION_DATE`). The demo is valued on its last day, 2026-11-30, so
its outputs are reproducible. All data in this repository is synthetic. See
[`docs/ROADMAP.md`](docs/ROADMAP.md) for the plan of record.

## Development

```bash
uv sync                                   # Python dependencies
sh scripts/install_hooks.sh               # privacy-guard pre-commit hook
uv run python scripts/portfolio.py        # engine output as JSON
uv run uvicorn backend.main:app --host 127.0.0.1 --port 5001   # live API

cd frontend && npm ci
npm run dev                               # static mode: reads frontend/static/data
PUBLIC_DATA_MODE=live npm run dev         # live mode: proxies /api to 127.0.0.1:5001
```

## Running the service locally

The account routes (`/api/me/*`) need Postgres, Supabase Auth, a master key and Redis.
Without a database URL they answer 503 and the public demo keeps working; without the
assistant's variables `/api/config` reports `assistant: false` and the rest works.

```bash
npx supabase start                        # Postgres + Auth + migrations (supabase/config.toml)
docker run -p 6379:6379 redis:7           # quotas, spend cap, rate limits

export DATABASE_URL=postgresql://bl_api:<password>@127.0.0.1:54322/postgres
export DATABASE_ADMIN_URL=postgresql://postgres:postgres@127.0.0.1:54322/postgres
export DATA_MASTER_KEY=k1:$(uv run python -c "import base64, os; print(base64.b64encode(os.urandom(32)).decode())")
export REDIS_URL=redis://localhost:6379/0
export SUPABASE_URL=http://127.0.0.1:54321
export SUPABASE_ANON_KEY=<anon key printed by `npx supabase start`>
export SUPABASE_SERVICE_ROLE_KEY=<service_role key printed by `npx supabase start`>
uv run uvicorn backend.main:app --port 5001

cd frontend && PUBLIC_DATA_MODE=live npm run dev
```

The `bl_api` role is created without a login by the migrations; give it one with
`alter role bl_api login password '<password>'`. For API-only work any Postgres 16 will do:
create a database, apply `tests/sql/auth_shim.sql` and `supabase/migrations/*.sql`, and sign
test tokens with `SUPABASE_JWT_SECRET`. Asymmetric tokens (RS256, ES256) are verified
against `SUPABASE_URL/auth/v1/.well-known/jwks.json`.

## Checks (the same commands CI runs)

```bash
uv run python scripts/privacy_guard.py    # denylisted terms in tracked files (warns if no denylist)
uv run pytest -q                          # test suite; TEST_DATABASE_URL points it at a Postgres
uv run bean-check demo/ledger/main.beancount
sh scripts/check.sh                       # ledger health gate
uv run python scripts/lens_check.py       # lens consistency
uv run python scripts/generate_demo.py --seed 42   # then: git diff --exit-code demo
uv run python scripts/export_static.py             # then: git diff --exit-code frontend/static/data
cd frontend && npm ci && npm test && npm run build
```

`scripts/lens_check.py` values every asset account in each declared lens and checks that no
holding drops out of a lens, that rate lenses differ from the base and from one another, and
that the inflation-adjusted lens sits below the base when inflation is positive.

Generated files (`demo/`, `frontend/static/data/`) are committed; regenerating them must
leave the tree unchanged.

## License

MIT — see [`LICENSE`](LICENSE).
