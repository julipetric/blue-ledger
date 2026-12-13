# Blue Ledger

A multi-currency investment tracker you talk to. Tell the assistant what you bought, sold or
moved; it prepares the accounting entry, and nothing is written until you press **Record**.

**Live demo:** https://blue-ledger-rose.vercel.app (fictional data; no account needed)

![Blue Ledger demo: raising monthly savings in Settings shortens a goal's ETA from 23 to 11 months, and a new currency lens appears on the dashboard](docs/images/demo.gif)

The recording is the app running locally on the synthetic demo data. It shows a savings goal
with its funding progress and ETA, then a settings edit (monthly savings and one more
currency lens) that recomputes the goal and the dashboard.

## The problem

A portfolio held in several currencies has no single answer to "am I up?". A holding can gain
in one currency and lose in another, and a gain in a local currency can be a loss in dollars
or after inflation. Blue Ledger values one set of holdings in every currency lens you
declare, at once: a base currency, exchange-rate currencies and inflation-adjusted
currencies. The demo uses US dollars, euros and dollars of January 2023;
`presets/argentina/` uses pesos, the MEP and CCL dollar rates and CER-adjusted pesos.

## What it does

- **An assistant for the books.** Ask about holdings, allocation or goals, or describe a
  transaction in your own words. It reads the portfolio through tools, asks when something is
  missing, and proposes the entry on a card ("Buy 10 WRLD on Alpha") with the beancount text
  behind a "Technical detail" toggle. You press Record or Discard.
- **Savings goals.** Goals are funded in order, with funding progress and an ETA estimated
  from your monthly savings (the estimate, not a committed date).
- **Configurable lenses and plan.** Settings reconfigure the book: which currencies are
  shown, the plan currency, goals, allocation rules and targets, and monthly savings. Drift
  alerts fire when a rule is breached, and a benchmark compares the portfolio with inflation
  or uninvested cash.
- **Privacy controls.** One page with the assistant switch, chat retention, an activity
  record of what was sent to the model, export, and account deletion.

| Dashboard | Goals | Settings |
|---|---|---|
| ![Dashboard with the same portfolio valued in several currencies](docs/images/dashboard.png) | ![Goals with funding progress and ETA](docs/images/goals.png) | ![Settings for currencies, savings, goals and rules](docs/images/settings.png) |

## Key engineering decisions

**1. The engine validates and describes entries; the model only proposes.** The assistant has
no write path. A proposed entry is checked by beancount against the full book (it must load,
balance and price every holding), the confirm card is built by the engine from the entry
itself (`vault.describe`), and Record appends at most once and refuses if the book changed
since the card was shown. Sells use FIFO lots and beancount computes the realized gain.
*Trade-off:* the assistant is less flexible than free-form bookkeeping. Postings that no known
pattern accounts for are listed on the card. An entry can still balance and be wrong (a
misread price, the wrong broker), so the person's review of the card is part of the design.

**2. Envelope encryption plus forced row-level security.** Each user has a data key, wrapped by
a master key held in the service's environment. The journal, settings, conversations and
proposals are encrypted value by value with AES-256-GCM. The API connects as a role without
`BYPASSRLS`, and each request runs in one transaction under forced row-level security for
that user. *Trade-off:* the service holds the keys, so this protects database copies and
backups and keeps users apart; it does not protect data from the service itself. Encrypted
values cannot be queried in SQL.

**3. Guard, quotas and a spend cap that fail closed.** Each message is cleaned and classified
by a Claude Haiku guard as in scope, out of scope or manipulation. Questions, decisions and
declined messages are limited per user per day, and a global daily spend cap is reserved
before every model request. If Redis is missing or a check fails, the request is refused.
*Trade-off:* an outage of the limit store takes the assistant down rather than letting it run
unmetered.

The article [Letting an LLM write to a ledger without trusting it](docs/articles/llm-and-the-ledger.md)
covers decision 1 in more depth.

## Architecture

```mermaid
flowchart LR
    app["Browser<br/>SvelteKit static app"] -->|"sign-in"| auth["Supabase Auth"]
    app -->|"token"| api["FastAPI on Vercel<br/>engine, store, guard, assistant"]
    api -->|"role bl_api, RLS"| pg[("Postgres<br/>encrypted books and chats")]
    api --> redis[("Redis<br/>quotas, spend cap")]
    api -->|"assistant on only"| llm["Anthropic API<br/>Haiku guard + assistant"]
```

The engine (`scripts/vault.py`) decrypts a book per request, computes every view, checks
drafts and appends entries behind a compare-and-set on the book version. The public demo
serves precomputed JSON, plus `POST /api/compute` so settings edits recompute on the
fictional data. Details and the request sequence are in
[docs/architecture.md](docs/architecture.md).

## Evals

`agent/evals/cases.json` holds the eval set for the assistant and the guard: the eight
transaction types, missing information, a new instrument, figures that must match the engine,
advice the assistant must not give, an injection in a message and in the book, a Spanish
request, and the guard's scope cases. `scripts/agent_eval.py` drives the guard and the
assistant in-process against the demo book with the real API and grades each case.

```bash
uv run python scripts/agent_eval.py                 # case count and cost estimate, no API call
uv run python scripts/agent_eval.py --yes-spend --max-usd 10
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

The `sell` and `yield-accrual` expectations of that run could not pass: they looked for the
draft's notation (`{}`, `{1.10 EUR}`), while the graded entry is the booked text, where the
engine prints the resolved lots and their dates. The cases now check the booked form, and the
prompt treats a commission as optional. No live run has measured these changes yet.

## Quick start

```bash
uv sync                                                        # Python dependencies
uv run uvicorn backend.main:app --host 127.0.0.1 --port 5001   # local API

cd frontend && npm ci
npm run dev                                                    # static mode, demo data
```

Static mode serves the demo data; settings edits call `POST /api/compute` on the local API,
which needs no database. Accounts and the assistant need Postgres, Redis and keys; see
[docs/development.md](docs/development.md).

## Documentation

- [docs/architecture.md](docs/architecture.md): components, request sequence, code layout, data locations
- [docs/security.md](docs/security.md): every privacy and security control and where it lives
- [docs/development.md](docs/development.md): configuration files, running the full service locally, the checks CI runs
- [docs/deploy.md](docs/deploy.md): deployment and the service's environment variables
- [docs/articles/llm-and-the-ledger.md](docs/articles/llm-and-the-ledger.md): the design of the assistant's write path
- [docs/ROADMAP.md](docs/ROADMAP.md): the plan of record

## License

MIT, see [`LICENSE`](LICENSE). All data in this repository is synthetic.
