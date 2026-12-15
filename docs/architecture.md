# Architecture

How the pieces fit together. Back to the [README](../README.md); controls are in [security.md](security.md), setup in [development.md](development.md).

## Components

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
| Model access | A provider port (`backend/llm/`) with one adapter, on the Anthropic Python SDK; guard on Claude Haiku 5.5 with structured output |
| Data | Supabase (Postgres, Auth), Upstash Redis |
| Crypto | AES-256-GCM envelope encryption (`cryptography`) |
| Quality | pytest against Postgres, Node tests, an eval set for the assistant and the guard, a privacy guard |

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
| `backend/llm/` | The model provider port, its registry and the Anthropic adapter, the only module that imports a provider's SDK. |
| `backend/guard.py` | Message hygiene and the scope classifier. |
| `backend/store.py`, `backend/crypt.py`, `backend/db.py` | Encrypted storage, envelope encryption, per-user transactions. |
| `backend/chat_limits.py`, `backend/kv.py` | Quotas, the spend cap, rate limits. |
| `backend/jobs.py` | Hourly expiry of conversations and idle sandboxes. |
| `agent/system.md`, `agent/tools.json` | The assistant's prompt and tool schemas. |
| `supabase/migrations/` | Postgres schema, row-level security, the `bl_api` role and grants. |
| `frontend/` | SvelteKit app; `src/lib/account.svelte.js` and `src/lib/assistant.js` talk to the API. |
| `docs/agent/` | Runbooks for an agent working on journal files on disk. |

## Model provider

The assistant and the guard call the model through `backend/llm/port.py`: one streaming request
for the conversation, one structured request for the guard, and the worst-case usage of each for
the spend cap. The adapter owns everything specific to a provider: request parameters, refusal
fallbacks, prompt caching, how usage is billed and what an error means. Conversations are stored
in the port's message format; blocks an adapter adds of its own, such as signed thinking, are
kept and sent back untouched.

To change provider:

1. Write `backend/llm/<name>.py` and register it in `backend/llm/__init__.py` and in
   `LLM_PROVIDERS` (`scripts/config.py`). Add its SDK to `pyproject.toml` and
   `api/requirements.txt`. The adapter leaves out opaque blocks of other providers.
2. Rewrite the consent and privacy texts that name the recipient, in both locales, then set
   `CONSENT_PROVIDER` and raise `CONSENT_VERSION` (`backend/agent/categories.py`). The assistant
   stays off while the configured provider is not the one the consent text names.
3. Run the evals (`scripts/agent_eval.py`) on the new models.
4. Set the key, `CHAT_MODEL`, `GUARD_MODEL`, their prices and `LLM_PROVIDER` ([deploy.md](deploy.md)).

## Data locations

Every data path comes from an environment variable; unset variables point to `demo/`. See
`scripts/config.py` for the full list (`LEDGER_FILE`, `LENSES_FILE`, `PLAN_FILE`,
`BUCKETS_FILE`, `PRICING_FILE`, `CHECK_FILE`, `PRICES_DIR`, `SNAPSHOT_LOG`, `FX_HISTORY_CSV`,
`CONTRIBUTIONS_CSV`, `VALUATION_DATE`). The demo is valued on its last day, 2026-11-30, so
its outputs are reproducible. All data in this repository is synthetic. See
[`ROADMAP.md`](ROADMAP.md) for the plan of record.
