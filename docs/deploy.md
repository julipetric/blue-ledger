# Deploying the hosted service

The public demo is a static build plus one Python function (`api/index.py`) on Vercel; it
needs no configuration. Accounts need two data stores: Supabase (Postgres and Auth) and
Redis. The design is in `docs/superpowers/specs/2026-12-03-hosted-service-design.md`.

## Topology

| Piece | Runs on | Holds |
|---|---|---|
| Static frontend | Vercel CDN | SvelteKit build; reads `/api/config` at runtime |
| API | Vercel Python function (FastAPI) | stateless; verifies tokens, computes views |
| Postgres | Supabase | books, accounts, commodities, transactions, postings, prices (RLS per user) |
| Auth | Supabase | email + password, magic link, anonymous guests; ES256 tokens via JWKS |
| Redis | Upstash | settings document per user, view cache, rate limits |

Without the database variables the API answers 503 on `/api/me/*`, `/api/config` reports
`auth: false`, and the frontend shows the public demo only.

## First-time setup

1. Accept the marketplace terms of Supabase and Upstash once, in the browser:
   `vercel integration add supabase` and `vercel integration add upstash/upstash-kv` print
   the acceptance link for the project's team when the terms are missing.
2. Run `sh scripts/provision.sh`. It provisions both stores, connects them to the project,
   applies `supabase/migrations/` and deploys to production.
3. In the Supabase dashboard (Authentication):
   - Sign In / Providers: enable **Anonymous sign-ins** (the "Try it as a guest" button).
     Every guest is a real `auth.users` row, so keep the sign-in rate limits
     (Authentication > Rate Limits) at their defaults or lower: they bound how fast anyone
     can create guests, and with them books. Leave CAPTCHA protection off: the web app does
     not send captcha tokens, so turning it on refuses every sign-in.
   - URL Configuration: set the **Site URL** to the production URL and add it to the
     redirect URLs, so magic links land on the app.
   - Email: keep confirmations on; the built-in mailer is rate limited, so a custom SMTP
     server is needed for more than a handful of sign-ups per hour.
4. Open the production URL: the header shows "Sign in".

## Environment variables

`scripts/config.py` reads each name below and falls back to the marketplace's names.

| Variable | Fallbacks | Needed for |
|---|---|---|
| `DATABASE_URL` | `POSTGRES_URL` | every `/api/me/*` route |
| `REDIS_URL` | `KV_URL` | persisted settings, view cache, rate limits |
| `SUPABASE_URL` | `NEXT_PUBLIC_SUPABASE_URL` | JWKS verification, `/api/config` |
| `SUPABASE_ANON_KEY` | `NEXT_PUBLIC_SUPABASE_ANON_KEY`, `SUPABASE_PUBLISHABLE_KEY` | `/api/config` (public) |
| `SUPABASE_JWT_SECRET` | none | only for projects that sign tokens with HS256 |

`POSTGRES_URL` is Supabase's transaction pooler: the store sends every statement
unprepared and strips the pooler's extra URL parameters, so it works as is.

## Purging stale guests

Anonymous users that never signed in again leave their book behind. Run this in the SQL
editor (or on a schedule) to remove guests older than 30 days; their books and every row in
them go with them (`on delete cascade`):

```sql
delete from auth.users where is_anonymous and created_at < now() - interval '30 days';
```

Each book is also capped by the backend (5,000 transactions, 1,000 accounts, 1,000
commodities, 100,000 prices; `backend/store.py`).

## Database access

The API roles are read-only: `authenticated` may only `select` (limited to the caller's own
rows by row-level security) and `anon` has no access. Every write goes through the backend,
which connects with `DATABASE_URL` as the database owner and runs the validation gate. Keep
it that way when adding migrations: do not grant `insert`, `update` or `delete` on these
tables to `anon` or `authenticated`.

## Schema changes

Add a migration under `supabase/migrations/` (timestamped file name), test it locally with
`npx supabase db reset`, then apply it with `sh scripts/provision.sh --no-deploy`.
