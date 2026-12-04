# Blue Ledger

A local-first, beancount-backed investment tracker for portfolios in several currencies.
Plain-text double-entry books are the source of truth. Holdings are valued in the currencies
you declare (the lenses): a base currency, exchange-rate currencies, and inflation-adjusted
currencies. A plan sets a planning lens, savings goals, allocation rules and targets, and
raises drift alerts when a rule is breached. A web dashboard shows it all, and an LLM agent
records trades from natural language through a validation gate.

The repository ships a synthetic international demo in `demo/`: dollars as the planning
currency, euros and GBP as rate lenses, and dollars of January 2023 as an inflation-adjusted
lens. The lenses, goals and rules are plain configuration, so the same engine can track any
set of currencies. `presets/argentina/` is one such configuration: pesos as the base, the MEP
and CCL dollar rates, and CER-adjusted pesos. See `presets/argentina/README.md`.

All data in this repository is synthetic. Real books live elsewhere and reach the engine
only through environment variables.

Live demo, built from `demo/`: https://blue-ledger-rose.vercel.app. Every push to `main`
deploys it; every pull request gets a preview.

See [`docs/ROADMAP.md`](docs/ROADMAP.md) for the plan of record.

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
| `scripts/record.py` | The validation gate, the only code path that appends to a journal. |
| `scripts/fetch_prices.py`, `scripts/pricebook.py` | Daily price pipeline and the lens price model. |
| `scripts/check.py`, `scripts/lens_check.py` | Ledger health gate and lens consistency check. |
| `scripts/generate_demo.py` | Writes the synthetic dataset in `demo/`. |
| `scripts/export_static.py` | Writes every API endpoint as JSON for the static site. |
| `presets/argentina/` | Configuration for an Argentine portfolio: lenses, price sources, example plan. |
| `backend/main.py` | FastAPI app over the engine. |
| `frontend/` | SvelteKit dashboard. |
| `docs/agent/` | Runbooks for the LLM agent. |

## Data locations

Every data path comes from an environment variable; unset variables point to `demo/`. See
`scripts/config.py` for the full list (`LEDGER_FILE`, `LENSES_FILE`, `PLAN_FILE`,
`BUCKETS_FILE`, `PRICING_FILE`, `CHECK_FILE`, `PRICES_DIR`, `SNAPSHOT_LOG`, `FX_HISTORY_CSV`,
`CONTRIBUTIONS_CSV`, `VALUATION_DATE`). The demo is valued on its last day, 2026-11-30, so its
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

## Checks (the same commands CI runs)

```bash
uv run python scripts/privacy_guard.py    # denylisted terms in tracked files (warns if no denylist)
uv run pytest -q                          # test suite, against demo/
uv run bean-check demo/ledger/main.beancount
sh scripts/check.sh                       # ledger health gate
uv run python scripts/lens_check.py       # lens consistency
uv run python scripts/generate_demo.py --seed 42   # then: git diff --exit-code demo
uv run python scripts/export_static.py             # then: git diff --exit-code frontend/static/data
cd frontend && npm ci && npm run build
```

`scripts/lens_check.py` values every asset account in each declared lens and checks that no
holding drops out of a lens, that rate lenses differ from the base and from one another, and
that the inflation-adjusted lens sits below the base when inflation is positive.

Generated files (`demo/`, `frontend/static/data/`) are committed; regenerating them must
leave the tree unchanged.

## License

MIT — see [`LICENSE`](LICENSE).
