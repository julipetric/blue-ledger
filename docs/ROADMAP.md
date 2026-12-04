# Roadmap

Blue Ledger is a local-first, beancount-backed, multi-currency investment tracker:
plain-text double-entry books as the source of truth, valuation through configurable
currency lenses, a plan with savings goals, allocation targets and drift alerts, a web
dashboard, and an LLM agent that records trades from natural language through a validation
gate.

This repository holds the code and a synthetic demo dataset. Real books live in a separate
private repository and reach the engine only through environment variables.

Each phase lists its scope, the decisions already taken, and acceptance criteria. A phase is
done when every criterion holds; then the next one starts. Phases that need the owner are
marked **CHECKPOINT** and stop there.

---

## Locked decisions

| Topic | Decision |
|---|---|
| Language | Code, comments, UI, docs and commit messages in English. |
| License | MIT. |
| Python | ≥ 3.12, managed with `uv`; beancount ≥ 3, FastAPI. |
| Frontend | SvelteKit 2 + Svelte 5 (runes), ECharts, `adapter-static` SPA. |
| Data location | Every data path comes from env vars (`LEDGER_FILE`, `PLAN_FILE`, `BUCKETS_FILE`, `SNAPSHOT_LOG`, `FX_HISTORY_CSV`, `CONTRIBUTIONS_CSV`, …). Defaults point to `demo/`. |
| Demo data | Fully synthetic and deterministic (fixed seed, fixed date range). Brokers are generic (`Alpha`, `Beta`, `Gamma`); instruments are fictional tickers that keep the real instrument classes. |
| Hosting | Vercel. The dashboard is a static build over pre-exported JSON. Python functions: the settings compute endpoint, and the agent (Phase 7–8). |
| Sync | GitHub Actions on a schedule, as a reusable workflow the private data repo calls. |
| Agent | One shared tool layer, exposed twice: as an MCP server and as a web chat on the Claude API. |
| LLM model | Read from env (`CHAT_MODEL`); default `claude-opus-5-5`. The public demo sets its own model and spend cap. |
| Write path | Every ledger write goes through the validation gate (`record` module): validate the draft against the full ledger in-process, append only on zero errors. No other code path writes a journal. |

---

## Phase 0 — Bootstrap

- Repo skeleton: `pyproject.toml` (uv), `frontend/`, `scripts/`, `backend/`, `tests/`,
  `demo/`, `.gitignore`, `LICENSE` (MIT), `README.md` stub.
- Privacy guard: `scripts/privacy_guard.py` scans tracked files for every term in
  `.privacy-denylist` (git-ignored, one term per line, matched case-insensitively as a whole
  word or phrase, so a name does not fire inside a longer English word) and exits non-zero on
  any hit. Wired as a git pre-commit hook (`scripts/install_hooks.sh`). When the denylist file
  is absent the guard prints a warning and passes, so CI and contributors are not blocked.
- Repo-local git identity uses the owner's GitHub noreply email (ask the owner for it; until
  then leave identity unset and do not commit).

**Done when:** `uv sync` works, the hook is installed, the guard catches a planted denylist
term and passes on a clean tree.

## Phase 1 — Engine port and generalization

Source: the private repo named in `CLAUDE.local.md`. Port **code only**, never data.

- Never copy: `ledger/`, `prices/`, `snapshots/`, `data/`, `plan.yaml`, `buckets.yaml`,
  `.fava.conf` values, `docs/plan-*.md`, `.planning/`, `.claude/`, `.opencode/`,
  `CLAUDE.md`, `AGENTS.md`.
- Port and clean: `scripts/` (portfolio, four_lens, record, check, snapshot,
  sync_contributions, seed_history, fetch_prices, ask_portfolio), `backend/main.py`,
  `frontend/`, `tests/`, `scripts/test_*.py`.
- Remove everything owner-specific from code:
  - Commodity colors and labels hard-coded in the holdings view → a `display:` section in
    `buckets.yaml`.
  - Free-text notes in the ladder view → `plan.yaml`.
  - The leveraged managed-account special case (an opaque parity unit with direct price
    edges to every lens) → a generic, config-driven "parity instruments" list; the price
    pipeline emits their bridges from config.
  - Comments that describe the owner's positions or people → rewritten as rules about the
    model.
- Price sources (public market-data APIs, BCRA/CER) stay as adapters; credentials only from
  env.
- Translate the agent runbooks (`conversational-entry`, `portfolio-queries`, `advisor`) to
  English as `docs/agent/*.md`, keeping the verb → transaction-type table, the
  one-clarifying-question rule, the 8 transaction templates and the non-directive advisor
  rules.

**Done when:** the privacy guard passes with the owner's denylist; no file mentions a real
broker the owner uses, a person, or an amount from the real books; the engine imports and runs
against any ledger given by env vars.

## Phase 2 — Synthetic demo dataset

- `scripts/generate_demo.py --seed 42` writes `demo/`: `ledger/` (accounts + yearly journals),
  `prices/`, `plan.yaml`, `buckets.yaml`, `snapshots/portfolio_log.jsonl`, FX and
  contributions CSVs. Output is committed.
- Range 2023-01-01 → 2026-11-30. Three generic brokers. Instrument classes: hard-currency
  sovereign bond, inflation-linked bond, local equity, foreign equity, local-currency
  money-market fund, dollar fund, fixed-term deposit, one leveraged parity instrument.
- Prices by seeded random walk per instrument; the exchange-rate lenses follow a trend with a
  realistic gap between them; the inflation index tracks a synthetic path; the cash benchmark's
  rate history is synthetic too.
- Activity covers all 8 transaction types (buy, FIFO sell with auto capital gain, transfer,
  fund subscription, redemption, FX conversion, dividend, yield accrual) and monthly
  contributions.
- The plan has targets that produce at least one drift breach and one savings goal in
  progress, so every view has something to show.

**Done when:** generation is byte-for-byte reproducible; `bean-check demo/ledger/main.beancount`
exits 0; `scripts/check.sh` is all GREEN on the demo; `four_lens.py` assertions pass.

## Phase 3 — Tests and CI

- Point every test at the demo dataset; replace assertions on real amounts with values derived
  from the generator or with structural/invariant checks.
- GitHub Actions `ci.yml`: privacy guard (no denylist in CI → warning), `uv run pytest`,
  `bean-check` on the demo, `check.sh`, frontend `npm ci && npm run build`, and a freshness
  check that regenerating the demo and the static export produces no diff.

**Done when:** CI passes locally via the same commands; README documents them.

## Phase 4 — Static export and Vercel

- `scripts/export_static.py` calls the same engine functions the API uses and writes one JSON
  file per endpoint to `frontend/static/data/`. Output is committed.
- Every frontend fetch goes through `$lib/api.js`, which reads `PUBLIC_DATA_MODE`
  (`static` → `/data/<name>.json`, `live` → `/api/<name>`).
- A visible "Synthetic demo data" banner in static mode.
- `vercel.json` / project settings for a static SvelteKit build.

**CHECKPOINT A — publish.** Before creating the GitHub repo and the first push: run the privacy
guard, list every tracked file, and wait for the owner's go-ahead. The owner creates the public
GitHub repo and links the Vercel project (needs their accounts).

**Done when:** the Vercel preview renders every tab from static JSON with no backend.

## Phase 5 — Visual redesign

- Use the `frontend-design` skill. Design tokens (color, type scale, spacing), light and dark
  themes, a matching ECharts theme, KPI cards, responsive layout down to mobile, empty and
  loading states.
- Tabs: Dashboard, Holdings, Allocation, Alerts, Goals; English copy throughout.

**Done when:** every tab is reviewed in both themes at desktop and mobile widths, with
screenshots attached to the PR.

## Phase 5.5 — Global lenses, goals and settings

Design: `docs/superpowers/specs/2026-12-03-global-lenses-and-goals-design.md`.

**Done when:** the acceptance criteria of the design hold, and the Settings tab recomputes
the views on the Vercel preview.

## Phase 6 — Scheduled sync (GitHub Actions)

- Reusable workflow `.github/workflows/sync.yml` (`workflow_call` + `schedule`): fetch prices,
  write snapshot, run `check.sh`, commit and push only if green.
- First a spike: confirm the Argentine market-data sources respond from GitHub-hosted runners.
  If any blocks them, document the fallback (another source, or a self-hosted runner).
- `docs/self-hosting.md`: how a private data repo calls the workflow with its own secrets.

**CHECKPOINT B — private repo.** Wiring the owner's private repo to the workflow (and later to
this engine as a dependency) changes real books: propose the exact diff and wait for approval.

## Phase 7 — Agent tool layer and MCP server

- `agent/tools.py`: `get_snapshot`, `query` (allocation / drift / goals /
  assess), `preview_transaction` (validate a draft, return the entry and any loader errors),
  `record_transaction` (validate again and persist).
- Storage backends behind one interface: `LocalStore` (files), `GitHubStore` (reads via the
  GitHub contents API, commits with the file's sha as precondition so concurrent writes
  conflict instead of overwriting), `EphemeralStore` (per-session in-memory copy, discarded).
- MCP server (Python MCP SDK, streamable HTTP) deployable as a Vercel function. Demo mode uses
  `EphemeralStore`; owner mode requires OAuth and uses `GitHubStore`.

**Done when:** the MCP server works from Claude Code locally against the demo, and a recorded
transaction in ephemeral mode never touches disk.

## Phase 8 — Web chat

- Chat UI in the SvelteKit app: streaming responses, and a confirm card that shows the
  beancount draft from `preview_transaction` before `record_transaction` runs.
- Backend `/api/chat` (FastAPI on Vercel Python runtime) using the Anthropic Python SDK tool
  runner over the same tool layer; system prompt built from `docs/agent/*.md`.
- Non-directive advisor rules enforced by a test (port `test_no_directive_tokens`).
- Demo safeguards: per-IP rate limit, max turns per session, output cap, daily spend cap,
  bot protection. Owner mode behind auth.

**CHECKPOINT C — spend.** Deploying anything that uses an API key spends the owner's money:
the owner sets the key, the demo model and the spend cap.

## Phase 9 — Portfolio polish

- English README: what it is, architecture diagram, the currency lenses, the validation gate,
  screenshots, a GIF of a trade recorded through the chat, live demo link, self-hosting guide.

---

## Checkpoints summary

| Id | When | Why the owner is needed |
|---|---|---|
| A | Before the first push | The repo becomes public; publication cannot be undone. |
| B | Before touching the private data repo | It holds the real books. |
| C | Before deploying anything with an API key | It spends money. |

Everything else proceeds without stopping. Commit locally at the end of each phase with a
conventional-commit message once a git identity is configured.
