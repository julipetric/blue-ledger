# Blue Ledger

A local-first, beancount-backed investment tracker for the Argentine market. Plain-text
double-entry books are the source of truth; holdings are valued through four currency lenses
(ARS nominal, inflation-adjusted ARS, USD MEP, USD CCL); a plan sets allocation targets and
raises drift alerts; a web dashboard shows it all; and an LLM agent records trades from natural
language through a validation gate.

All data in this repository is synthetic (`demo/`). Real books live elsewhere and reach the
engine only through environment variables.

Live demo, built from `demo/`: https://blue-ledger-rose.vercel.app. Every push to `main`
deploys it; every pull request gets a preview.

See [`docs/ROADMAP.md`](docs/ROADMAP.md) for the plan of record.

## Layout

| Path | Contents |
|---|---|
| `scripts/portfolio.py` | The engine: allocation, drift, holdings, ladder, milestones, totals. |
| `scripts/record.py` | The validation gate, the only code path that appends to a journal. |
| `scripts/fetch_prices.py`, `scripts/pricebook.py` | Daily price pipeline and the lens price model. |
| `scripts/check.py`, `scripts/four_lens.py` | Ledger health gate and four-lens consistency check. |
| `scripts/generate_demo.py` | Writes the synthetic dataset in `demo/`. |
| `scripts/export_static.py` | Writes every API endpoint as JSON for the static site. |
| `backend/main.py` | FastAPI app over the engine. |
| `frontend/` | SvelteKit dashboard. |
| `docs/agent/` | Runbooks for the LLM agent. |

## Data locations

Every data path comes from an environment variable; unset variables point to `demo/`. See
`scripts/config.py` for the full list (`LEDGER_FILE`, `PLAN_FILE`, `BUCKETS_FILE`,
`PRICING_FILE`, `CHECK_FILE`, `PRICES_DIR`, `SNAPSHOT_LOG`, `FX_HISTORY_CSV`,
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
uv run python scripts/four_lens.py        # four-lens consistency
uv run python scripts/generate_demo.py --seed 42   # then: git diff --exit-code demo
uv run python scripts/export_static.py             # then: git diff --exit-code frontend/static/data
cd frontend && npm ci && npm run build
```

Generated files (`demo/`, `frontend/static/data/`) are committed; regenerating them must
leave the tree unchanged.

## License

MIT — see [`LICENSE`](LICENSE).
