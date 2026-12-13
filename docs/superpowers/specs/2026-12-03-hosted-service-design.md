# Hosted service: accounts, stored books and per-user settings

Status: design record. Signed-in books follow 2026-12-05-server-assistant-and-trust-design.md.

## Intent

Blue Ledger becomes a deployed multi-user service: a visitor can sign up, get a book of
their own (seeded from the demo or empty), record transactions through the validation gate,
edit their goals and settings, and see every view computed from their data. The public
demo keeps working without an account. The point is to show the design of a whole
solution: auth, relational storage of the journal, a key-value store for configuration and
caching, a stateless compute tier and a static frontend, each with a clear reason to exist.

Non-goals: real money movement, broker integrations, price fetching for user books (a book
values at its own latest prices), multiple books per user in the UI, teams or sharing.

Anti-goals: anything that lets one user read another user's data; any write to a book that
bypasses the beancount validation gate; secrets in the repository or the frontend bundle.

## Architecture

```
browser (SvelteKit static, supabase-js)
   │  Supabase Auth: email + password, magic link, anonymous guest
   │  Authorization: Bearer <access token>
   ▼
Vercel Python function: FastAPI (api/index.py → backend.app)
   ├── verifies the token (Supabase JWKS, or the project's HS256 secret)
   ├── Postgres (Supabase): books, accounts, commodities, transactions, postings, prices
   │      rows → beancount text → loader → engine (scripts/*) → views
   ├── Redis: settings document per user, computed-view cache, rate limits
   └── bundled demo/ for anonymous requests
```

The engine stays file-format agnostic: a stored book renders to beancount text and loads
with the same loader the CLI uses, so every number a signed-in user sees comes from the code
path the tests already cover.

## Data

### Postgres (Supabase), `supabase/migrations/`

All tables carry `book_id`; row-level security allows a row only when its book's `user_id`
is `auth.uid()`. The API connects with the database URL and scopes every statement by the
caller's book itself, so RLS is a second wall, and it is the only wall for reads the
browser makes directly with the anon key.

| table | columns |
|---|---|
| `books` | `id uuid pk`, `user_id uuid → auth.users unique`, `title`, `options jsonb` (operating currencies, booking method), `lenses jsonb` (lenses.yaml contents), `version bigint` (bumped on every write), `created_at` |
| `commodities` | `book_id`, `symbol`, `name`, `date`; pk (`book_id`, `symbol`) |
| `accounts` | `book_id`, `name`, `open_date`, `close_date`, `currencies text[]`; pk (`book_id`, `name`) |
| `transactions` | `id bigint identity pk`, `book_id`, `date`, `flag`, `payee`, `narration`, `tags text[]`, `links text[]`, `created_at` |
| `postings` | `id bigint identity pk`, `transaction_id → transactions on delete cascade`, `position smallint`, `account`, `units numeric`, `currency`, `cost numeric null`, `cost_currency`, `cost_date date`, `price numeric null`, `price_currency` |
| `prices` | `book_id`, `date`, `commodity`, `amount numeric`, `currency`; pk (`book_id`, `date`, `commodity`, `currency`) |

Transactions are stored **booked**: every posting has its units, and lot postings carry the
cost and acquisition date beancount resolved (a `{}` FIFO sell becomes one posting per lot,
the capital-gain posting carries its computed amount). Rendering is therefore
deterministic, and SQL alone can answer balance questions (a view `account_balances` sums
units per account and currency).

### Redis

| key | value | lifetime |
|---|---|---|
| `bl:settings:{user_id}` | settings document (JSON, the shape of `scripts/settings.py`) | permanent |
| `bl:views:{user_id}:{book_version}:{settings_hash}` | all computed views (JSON) | 1 hour |
| `bl:rate:{user_or_ip}:{minute}` | request counter | 2 minutes |

A user without a stored document gets the document derived from their book's plan
defaults (the demo plan for a seeded book).

## API (all JSON, under `/api`)

Anonymous (unchanged or from the lenses plan):
- `GET /api/{view}`: the demo views of `scripts/views.py`.
- `POST /api/compute` body = settings document → `{views: {name: body}}` on the demo; 422
  `{detail: [messages]}`; 413 above 64 KiB.
- `GET /api/config` → `{supabase_url, supabase_anon_key, auth: bool}` (public values; the
  static frontend reads them at runtime, so one build serves every environment).

Signed in (`Authorization: Bearer`; 401 without a valid token):
- `GET /api/me` → `{user: {id, email, anonymous}, book: {id, title, version} | null}`
- `POST /api/me/book` body `{seed: "demo" | "empty"}` → 201 book; 409 if one exists.
- `DELETE /api/me/book` → 204 (deletes the book and its settings).
- `GET /api/me/views` → `{version, views: {name: body}}` every view except `history`, computed
  for the user's book with the user's settings (cached in Redis).
- `GET /api/me/settings` → `{settings, choices}`; `PUT /api/me/settings` body = document →
  validated, stored, returns `{settings, choices}`; 422 with messages.
- `GET /api/me/transactions?limit=50&before=<id>&account=<prefix>` →
  `{items: [{id, date, flag, payee, narration, tags, postings: [...]}], next: id | null}`
- `POST /api/me/transactions/preview` body `{text}` → `{ok, errors: [str]}`
- `POST /api/me/transactions` body `{text}` → 201 `{ok: true, ids: [..], version}` or 422
  `{ok: false, errors}`. The draft must contain only transactions and prices (opens are
  accepted too); it is validated by loading the stored book plus the draft; on success the
  booked entries are inserted in one database transaction and `books.version` increments.
- Rate limit: 60 requests per minute per user on `/api/me/*`, 429 beyond.

## Configuration (env vars; Vercel marketplace names accepted)

`DATABASE_URL` (else `POSTGRES_URL`), `REDIS_URL` (else `KV_URL`), `SUPABASE_URL` (else
`NEXT_PUBLIC_SUPABASE_URL`), `SUPABASE_ANON_KEY` (else `NEXT_PUBLIC_SUPABASE_ANON_KEY`,
`SUPABASE_PUBLISHABLE_KEY`), `SUPABASE_JWT_SECRET` (optional; HS256 fallback). Without a
database URL the signed-in routes answer 503 and the frontend hides sign-in.

## Local development

`npx supabase start` (Docker) runs Postgres + Auth with the migrations in
`supabase/migrations/` and anonymous sign-in enabled in `supabase/config.toml`; Redis runs
from `docker compose up redis`. `scripts/dev.sh` prints the env to export. Tests use a real
Postgres when `TEST_DATABASE_URL` is set (CI starts a service container) and `fakeredis`
always; database tests skip without it.

## Decisions (made on the owner's behalf; alternatives kept for the report)

1. Store the journal relationally with booked postings — alternatives: one text blob per
   book (simplest, no SQL value) or raw unbooked postings (keeps `{}`, but rendering then
   depends on booking order and SQL balances are wrong for sells).
2. One FastAPI function on Vercel for every route — alternative: Supabase Edge Functions
   (TypeScript; would duplicate the Python engine).
3. Settings in Redis as one document per user — alternative: a `settings jsonb` column in
   Postgres (fewer services). Redis is kept because the owner asked for it and it also
   serves the view cache and rate limits, which Postgres would do poorly.
4. Anonymous guest sign-in seeds a demo book — alternative: email-only sign-up (more
   friction for a recruiter clicking through).
5. Runtime `/api/config` for public Supabase values — alternative: build-time
   `PUBLIC_*` vars (one build per environment).
