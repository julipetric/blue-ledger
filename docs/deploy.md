# Deploying the hosted service

The public demo is a static build plus one Python function (`api/index.py`) on Vercel; it
needs no configuration. Accounts need two data stores: Supabase (Postgres and Auth) and
Redis. The design is in `docs/superpowers/specs/2026-12-04-zero-knowledge-design.md`: the
service stores only ciphertext.

## Topology

| Piece | Runs on | Holds |
|---|---|---|
| Static frontend | Vercel CDN | SvelteKit build; reads `/api/config` at runtime |
| API | Vercel Python function (FastAPI) | stateless; verifies tokens, stores and returns ciphertext |
| Postgres | Supabase | one encrypted vault per user: KDF parameters, wrapped key, book ciphertext, version (RLS: select own row only) |
| Auth | Supabase | email + password (the password is a secret the browser derives; magic links are not used); ES256 tokens via JWKS |
| Redis | Upstash | encrypted settings per user, rate limits, the public demo's view cache |

Without the database variables the API answers 503 on `/api/me/*`, `/api/config` reports
`auth: false`, and the frontend shows the public demo only.

## First-time setup

1. Accept the marketplace terms of Supabase and Upstash once, in the browser:
   `vercel integration add supabase` and `vercel integration add upstash/upstash-kv` print
   the acceptance link for the project's team when the terms are missing.
2. Run `sh scripts/provision.sh`. It provisions both stores, connects them to the project,
   applies `supabase/migrations/` and deploys to production. The vaults migration drops the
   relational book tables and their rows, so books stored under that earlier schema are
   discarded: take a dump first if any of them matter.
3. In the Supabase dashboard (Authentication):
   - Sign In / Providers: keep **Email** on and turn **Anonymous sign-ins** OFF. Guests are
     local-only: their book stays in the browser and never reaches the service, so they need no
     account; the API refuses tokens of anonymous users (403) on every `/api/me` route even if
     the setting is on. Magic links are not used. Leave CAPTCHA protection off: the web app does not send
     captcha tokens, so turning it on refuses every sign-in.
   - URL Configuration: set the **Site URL** to the production URL and add it to the
     redirect URLs, so the password-reset email lands on the app.
   - Email: keep confirmations on; the built-in mailer is rate limited, so a custom SMTP
     server is needed for more than a handful of sign-ups per hour.
4. Open the production URL: the header shows "Sign in".

## Environment variables

`scripts/config.py` reads each name below and falls back to the marketplace's names.

| Variable | Fallbacks | Needed for |
|---|---|---|
| `DATABASE_URL` | `POSTGRES_URL` | every `/api/me/*` route |
| `REDIS_URL` | `KV_URL` | persisted settings, rate limits, the demo's view cache |
| `SUPABASE_URL` | `NEXT_PUBLIC_SUPABASE_URL` | JWKS verification, `/api/config` |
| `SUPABASE_ANON_KEY` | `NEXT_PUBLIC_SUPABASE_ANON_KEY`, `SUPABASE_PUBLISHABLE_KEY` | `/api/config` (public) |
| `SUPABASE_JWT_SECRET` | none | only for projects that sign tokens with HS256 |

`POSTGRES_URL` is Supabase's transaction pooler: the store sends every statement
unprepared and strips the pooler's extra URL parameters, so it works as is.

## Limits

Each vault is capped by the backend: the book's ciphertext at 4 MiB, the settings ciphertext
at 64 KiB, the wrapped key and the KDF record at 1 KiB each (`backend/vault.py`). The database
repeats those caps as check constraints.

## Database access

The API roles are read-only: `authenticated` may only `select` (limited to the caller's own
rows by row-level security) and `anon` has no access. Every write goes through the backend,
which connects with `DATABASE_URL` as the database owner and checks sizes, formats and book
versions. Keep it that way when adding migrations: do not grant `insert`, `update` or
`delete` on these tables to `anon` or `authenticated`.

## Schema changes

Add a migration under `supabase/migrations/` (timestamped file name), test it locally with
`npx supabase db reset`, then apply it with `sh scripts/provision.sh --no-deploy`.
