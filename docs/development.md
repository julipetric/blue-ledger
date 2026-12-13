# Development

Back to the [README](../README.md); deployment variables are in [deploy.md](deploy.md).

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
listed in [`deploy.md`](deploy.md).

## Local commands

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

