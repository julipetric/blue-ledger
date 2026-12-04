# Blue Ledger

A multi-currency investment tracker built on plain-text double-entry books
([beancount](https://github.com/beancount/beancount)), with **zero-knowledge accounts**: a
signed-in user's portfolio is encrypted in the browser with a key only their password can
open, and every number is computed in the browser by the same Python engine the server
runs. The server stores ciphertext and cannot read a portfolio, the operator included.

**Live:** https://blue-ledger-rose.vercel.app — a public demo with fictional data, accounts,
and a guest mode that keeps a portfolio in the browser only.

## What it does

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
- **Settings in the UI.** Lenses, goals, rules and buckets are editable, validated and
  recomputed on the spot.
- **An LLM agent for self-hosted books.** Runbooks in `docs/agent/` let an agent record
  trades from natural language, through the same gate, into journal files on disk.

## Privacy model

```mermaid
flowchart LR
    subgraph browser["Browser"]
        direction LR
        pw(["password + email"]) -->|"Argon2id<br/>64 MiB, 3 passes"| mk["master key<br/>never stored"]
        mk -->|"HKDF 'auth'"| auth["auth secret"]
        mk -->|"HKDF 'wrap'"| wrap["wrapping key"]
        wrap -->|"unwraps"| uk["user key<br/>AES-256-GCM"]
        data(["journal and settings"]) --> enc{{"encrypt<br/>AAD = user id + purpose"}}
        uk --> enc
    end
    subgraph server["Server side"]
        direction TB
        sa[("Supabase Auth<br/>bcrypt of the auth secret")]
        pg[("Postgres: wrapped key<br/>and book ciphertext")]
        rd[("Redis: settings ciphertext")]
    end
    auth -->|"sign-in, in place of the password"| sa
    uk -.->|"stored only wrapped"| pg
    enc -->|"v1. ciphertext"| pg
    enc -->|"v1. ciphertext"| rd
```

- The password never leaves the browser. Supabase receives a derived secret it cannot turn
  into the wrapping key.
- The book and the settings are stored only as AES-256-GCM ciphertext, bound to the user and
  to their purpose. Views are computed in a Web Worker running the engine on Pyodide
  (CPython on WebAssembly); nothing computed is sent back.
- A forgotten password cannot be recovered: a reset starts an empty portfolio. Encrypted
  backups (opened by the password they were made with) and a plain `.beancount` export are
  in the account menu.
- Whoever holds the database can still try to guess a password offline, at the cost of one
  Argon2id evaluation (64 MiB, 3 passes) per guess, so passwords must be at least 12
  characters and pass a strength check. The server could also serve an older copy of the
  encrypted data or delete it; it cannot read or alter it undetected.
- The server sees the email, timestamps, blob sizes and request metadata. The engine and its
  libraries are served from the site itself, pinned by SHA-256, under a strict content
  security policy. Details: the in-app privacy page and
  [`docs/superpowers/specs/2026-12-04-zero-knowledge-design.md`](docs/superpowers/specs/2026-12-04-zero-knowledge-design.md).

## Architecture

```mermaid
flowchart LR
    subgraph client["Browser"]
        direction TB
        crypto["WebCrypto + Argon2id"]
        app["SvelteKit app<br/>static, from the Vercel CDN"]
        worker["Engine worker<br/>Pyodide + beancount + scripts/"]
        idb[("IndexedDB<br/>guest books only")]
        crypto <--> app
        app <-->|"journal in,<br/>views out"| worker
        app <-.-> idb
    end
    subgraph supa_auth["Supabase"]
        gotrue["Auth<br/>sign-up, sign-in, reset"]
    end
    subgraph vercel["Vercel"]
        api["FastAPI<br/>one Python function"]
    end
    subgraph stores["Storage: ciphertext only"]
        direction TB
        pg[("Supabase Postgres<br/>vaults: wrapped key + book<br/>RLS, read-only roles")]
        redis[("Upstash Redis<br/>settings, rate limits")]
    end
    app -->|"derived auth secret"| gotrue
    app -->|"token + ciphertext"| api
    api -.->|"JWKS"| gotrue
    api --> pg
    api --> redis
```

Signing in and opening a book; every arrow that leaves the browser carries a derived secret or
ciphertext:

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant B as Browser
    participant W as Engine worker
    participant A as Supabase Auth
    participant S as API
    U->>B: email + password
    B-)W: boot Pyodide and the engine
    Note over B: Argon2id → master key<br/>HKDF → auth secret, wrapping key
    B->>A: sign in with the auth secret
    A-->>B: session token
    B->>S: GET /api/me
    S-->>B: KDF parameters, wrapped key
    Note over B: unwrap the user key
    B->>S: GET /api/me/book and /api/me/settings
    S-->>B: ciphertexts
    Note over B: decrypt with AES-256-GCM
    B->>W: views(journal, settings)
    W-->>B: every view, computed locally
    Note over B,S: A write runs the other way: the engine checks the draft, the browser<br/>encrypts the new book and PUTs it with base_version (409 when stale).
```

The API is a ciphertext store with optimistic versioning (`409` on a stale write), size
caps and per-user rate limits; the database roles the browser can use are read-only. The
public demo's views are precomputed JSON plus `POST /api/compute` for settings edits on the
fictional data. Deployment: [`docs/deploy.md`](docs/deploy.md).

| Layer | Technology |
|---|---|
| Ledger and engine | beancount 3, beanquery, Python 3.12 (3.13 on Pyodide) |
| Frontend | SvelteKit 2, Svelte 5, ECharts |
| In-browser compute | Pyodide 0.29 in a Web Worker |
| Crypto | WebCrypto (HKDF, AES-256-GCM), Argon2id |
| API | FastAPI on Vercel Functions |
| Data | Supabase (Postgres, Auth), Upstash Redis |
| Quality | pytest (Postgres in CI), Node tests, Playwright end-to-end runs, a privacy guard |

All data in this repository is synthetic. A self-hosted install reads real books only
through environment variables. See [`docs/ROADMAP.md`](docs/ROADMAP.md) for the plan of record.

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

## Layout

| Path | Contents |
|---|---|
| `scripts/portfolio.py` | The engine: allocation, drift, goals, targets, holdings, totals. |
| `scripts/lenses.py` | Loads the lens and benchmark configuration. |
| `scripts/record.py` | The validation gate for files on disk, the only code path that appends to a journal file. |
| `scripts/vault.py` | The engine's entry point for browser books: seed, draft gate, append, settings, views, journal. |
| `scripts/fetch_prices.py`, `scripts/pricebook.py` | Daily price pipeline and the lens price model. |
| `scripts/check.py`, `scripts/lens_check.py` | Ledger health gate and lens consistency check. |
| `scripts/generate_demo.py` | Writes the synthetic dataset in `demo/`. |
| `scripts/export_static.py` | Writes every API endpoint as JSON for the static site. |
| `presets/argentina/` | Configuration for an Argentine portfolio: lenses, price sources, example plan. |
| `backend/main.py` | FastAPI app: the public demo routes and `/api/me/*`. |
| `backend/me.py`, `backend/vault.py` | Account routes and the ciphertext store. |
| `supabase/migrations/` | Postgres schema, row-level security and grants. |
| `frontend/` | SvelteKit app. |
| `frontend/src/lib/crypto.js`, `frontend/src/lib/engine.js` | Key derivation and encryption; the Pyodide engine worker. |
| `frontend/scripts/engine-assets.mjs` | Builds `/engine/` from pinned, hash-checked Pyodide files and wheels. |
| `docs/agent/` | Runbooks for the LLM agent. |

## Data locations

Every data path comes from an environment variable; unset variables point to `demo/`. See
`scripts/config.py` for the full list (`LEDGER_FILE`, `LENSES_FILE`, `PLAN_FILE`,
`BUCKETS_FILE`, `PRICING_FILE`, `CHECK_FILE`, `PRICES_DIR`, `SNAPSHOT_LOG`, `FX_HISTORY_CSV`,
`CONTRIBUTIONS_CSV`, `VALUATION_DATE`, `DATABASE_URL`, `REDIS_URL`, `SUPABASE_URL`,
`SUPABASE_ANON_KEY`, `SUPABASE_JWT_SECRET`). The demo is valued on its last day, 2026-11-30, so its
outputs are reproducible.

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

The account routes (`/api/me/*`) need Postgres, Supabase Auth and, optionally, Redis.
Without a database URL they answer 503 and the public demo keeps working.

```bash
npx supabase start                        # Postgres + Auth + migrations (supabase/config.toml)
docker run -p 6379:6379 redis:7           # settings ciphertext and rate limits

export DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:54322/postgres
export REDIS_URL=redis://localhost:6379/0
export SUPABASE_URL=http://127.0.0.1:54321
export SUPABASE_ANON_KEY=<anon key printed by `npx supabase start`>
export SUPABASE_JWT_SECRET=<JWT secret printed by `npx supabase start`>   # optional; HS256 tokens
uv run uvicorn backend.main:app --port 5001

cd frontend && PUBLIC_DATA_MODE=live npm run dev   # builds /engine/ first, then serves the app
```

For API-only work any Postgres 16 will do: create a database, apply `tests/sql/auth_shim.sql`
and `supabase/migrations/*.sql`, and sign test tokens with `SUPABASE_JWT_SECRET`. Without
`REDIS_URL` the API still runs: settings ciphertext is kept in process memory and requests
are not rate limited. Asymmetric tokens (RS256, ES256) are verified against
`SUPABASE_URL/auth/v1/.well-known/jwks.json`.

## Checks (the same commands CI runs)

```bash
uv run python scripts/privacy_guard.py    # denylisted terms in tracked files (warns if no denylist)
uv run pytest -q                          # test suite, against demo/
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
