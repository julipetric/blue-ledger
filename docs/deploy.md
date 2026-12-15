# Deploying the hosted service

The public demo is a static build plus one Python function (`api/index.py`) on Vercel; it
needs no configuration. Accounts need Supabase (Postgres and Auth), Redis and a master key;
the assistant also needs an Anthropic API key, its prices and a daily spend cap. The design
is in `docs/superpowers/specs/2026-12-05-server-assistant-and-trust-design.md`.

## Topology

| Piece | Runs on | Holds |
|---|---|---|
| Static frontend | Vercel CDN | SvelteKit build; reads `/api/config` at runtime |
| API | Vercel Python function (FastAPI) | stateless; verifies tokens, decrypts and computes per request, streams the assistant |
| Expiry job | Vercel Schedule, hourly, `POST /api/jobs/expire` | deletes expired conversations and sandboxes idle for 7 days |
| Postgres | Supabase | per-user books, settings, conversations and proposals (encrypted), preferences and activity; forced row-level security |
| Auth | Supabase | email + password, optional TOTP, anonymous sign-ins for sandboxes; ES256 tokens via JWKS |
| Redis | Upstash | rate limits, question and declined quotas, the daily spend counter, sandbox creations, the demo's view cache |
| Model | Anthropic API | receives a message and the data the assistant reads, only for people who turned the assistant on |

Without the database variables the API answers 503 on `/api/me/*`, `/api/config` reports
`auth: false`, and the frontend shows the public demo only. Without the assistant's
variables `/api/config` reports `assistant: false`, the assistant routes answer 503 and
everything else works.

## First-time setup

1. Accept the marketplace terms of Supabase and Upstash once, in the browser:
   `vercel integration add supabase` and `vercel integration add upstash/upstash-kv` print
   the acceptance link for the project's team when the terms are missing.
2. Choose a password for the `bl_api` role (at least 24 characters: letters, digits and
   `_.~-`) and run
   `BL_API_DB_PASSWORD=<password> sh scripts/provision.sh`. It provisions both stores,
   connects them to the project, applies `supabase/migrations/`, gives `bl_api` that login
   password, prints the `DATABASE_URL` to set, and deploys to production. The service
   migration drops the earlier `vaults` table and its rows.
3. Set the variables of the next section on the project (Production), then redeploy.
4. In the Supabase dashboard (Authentication):
   - Sign In / Providers: keep **Email** on and turn **Anonymous sign-ins** ON: sandboxes
     are anonymous users. Leave CAPTCHA protection off: the web app does not send captcha
     tokens, so turning it on refuses every sign-in.
   - Multi-Factor: turn **TOTP** on (enrolment and verification).
   - Passwords: set the minimum length to 12. The app asks for 12 characters, and the
     server-side rule is Supabase's.

   `supabase/config.toml` carries the same settings for a local `npx supabase start`.
   - URL Configuration: set the **Site URL** to the production URL and add it to the
     redirect URLs, so the password-reset email lands on the app.
   - Email: keep confirmations on; the built-in mailer is rate limited, so a custom SMTP
     server is needed for more than a handful of sign-ups per hour.
5. In the Anthropic console, set a monthly spend limit on the API key's workspace. It is
   the outer bound; `CHAT_DAILY_USD_CAP` is the service's own.
6. Open the production URL: the header shows "Sign in", and the sign-in page offers "Try it
   without an account", which opens a sandbox.

## Environment variables

`scripts/config.py` reads each name below except `DATA_MASTER_KEY`, which
`backend/crypt.py` reads; the marketplace's names are fallbacks where listed.

| Variable | Fallbacks | Needed for |
|---|---|---|
| `DATABASE_URL` | none | every `/api/me/*` route; must connect as `bl_api` (printed by `provision.sh`) |
| `DATABASE_ADMIN_URL` | none | account deletion and the expiry job; the owner role (`POSTGRES_URL_NON_POOLING`) |
| `DATA_MASTER_KEY` | none | encryption at rest; see "Master key" |
| `REDIS_URL` | `KV_URL` | rate limits, quotas, spend cap, sandbox creations, the demo's view cache |
| `SUPABASE_URL` | `NEXT_PUBLIC_SUPABASE_URL` | JWKS verification, account deletion, `/api/config` |
| `SUPABASE_ANON_KEY` | `NEXT_PUBLIC_SUPABASE_ANON_KEY`, `SUPABASE_PUBLISHABLE_KEY` | `/api/config` (public) |
| `SUPABASE_SERVICE_ROLE_KEY` | none | deleting the sign-in on account deletion and sandbox expiry |
| `SUPABASE_JWT_SECRET` | none | only for projects that sign tokens with HS256 |
| `CRON_SECRET` | none | the expiry job; Vercel sends it as `Authorization: Bearer`; 16+ characters |
| `LLM_PROVIDER` | `anthropic` | the model provider; the assistant is off unless it is the one the consent text names |
| `ANTHROPIC_API_KEY` | none | the assistant and the guard |
| `CHAT_MODEL` | `claude-opus-5-5` | the assistant's model |
| `GUARD_MODEL` | `claude-haiku-5-5` | the guard's model |
| `CHAT_DAILY_USD_CAP` | none | USD the assistant and the guard may spend per UTC day, across all users |
| `CHAT_PRICE_INPUT`, `CHAT_PRICE_OUTPUT` | none | USD per million input and output tokens of `CHAT_MODEL` |
| `GUARD_PRICE_INPUT`, `GUARD_PRICE_OUTPUT` | `0.10`, `0.50` | USD per million tokens of `GUARD_MODEL`; the defaults are those of Claude Haiku 5.5, and any other guard model needs both set |

The assistant is on for the deployment only when `ANTHROPIC_API_KEY`, `CHAT_DAILY_USD_CAP`,
both chat prices, Redis and `DATABASE_URL` are all present. Prices per million tokens:
Claude Opus 5.5 $4 / $20, Sonnet 5.5 $2 / $10, Haiku 5.5 $0.10 / $0.50.

## Turning the assistant off

Remove `ANTHROPIC_API_KEY` or `CHAT_DAILY_USD_CAP` and redeploy: `/api/config` reports
`assistant: false`, the assistant page says so, and no request reaches Anthropic. Books,
views, the journal and the privacy controls keep working. A changed `CHAT_DAILY_USD_CAP`
applies once the project is redeployed; once the day's cap is reserved the assistant
answers 429 until the next UTC day.

## Master key

`DATA_MASTER_KEY` is `<kid>:<base64 of 32 random bytes>`, for example:

```bash
echo "k1:$(uv run python -c "import base64, os; print(base64.b64encode(os.urandom(32)).decode())")"
```

- Keep a copy outside Vercel (a password manager). Losing it makes every stored book,
  setting and conversation unreadable; there is no recovery.
- Rotation: put a new entry first (`k2:<new>,k1:<old>`) and redeploy. New data keys are
  wrapped with the first entry; every entry can unwrap. Then re-wrap the stored keys with
  `uv run python scripts/rewrap_keys.py` (`DATABASE_ADMIN_URL` and `DATA_MASTER_KEY` set;
  `--dry-run` first). It prints `rewrapped N, current N, failed N`, can be repeated, and
  exits 1 when any key failed. Remove the old entry only after a run reports `failed 0`.
- Never set it in Preview environments that share the production database.

## Limits

Request bodies: a draft or settings document 64 KiB, an assistant message request 32 KiB
with the text itself at most 2,000 characters. Per user: 60 account requests a minute, 50
assistant questions a day (20 for a sandbox), 100 Record or Discard answers a day (40 for a
sandbox), 20 declined messages a day; per conversation, 10 questions and 20 proposed
entries. Per client address: 5 sandbox creations a day. The per-minute limit needs Redis and
is skipped without it; the daily quotas, the spend cap and sandbox creation refuse instead. Constants live at the top of
`backend/me.py`, `backend/assistant.py` and `backend/chat_limits.py`.

## Database access

The API connects as `bl_api`, which has no `BYPASSRLS` and only data privileges on the
service's tables. Every table forces row-level security keyed on `app.user_id`, which each
request sets inside its own transaction (`backend/db.py`). The `anon` and `authenticated`
roles have no access to these tables. Keep it that way when adding migrations: enable and
force RLS on every new table, add the policy, grant only what `bl_api` needs, and never
grant to `anon` or `authenticated`.

## Schema changes

Add a migration under `supabase/migrations/` (timestamped file name), test it locally with
`npx supabase db reset`, then apply it with
`BL_API_DB_PASSWORD=<password> sh scripts/provision.sh --no-deploy`.
