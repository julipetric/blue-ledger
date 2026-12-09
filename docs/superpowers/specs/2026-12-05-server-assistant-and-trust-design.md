# Server-side assistant with confidentiality as a product feature

Status: approved by the owner; implemented by `docs/superpowers/plans/2026-12-09-server-assistant-and-trust.md`.

Supersedes `2026-12-04-zero-knowledge-design.md` and `2026-12-04-in-browser-agent-design.md`.

## Intent

Blue Ledger is a portfolio piece for work on LLMs in a business setting. The product is a
conversation: a person talks to an assistant that answers questions about their portfolio and
records operations; the dashboard shows assets, charts and results. Beancount is the engine
underneath and stays out of sight.

Running the assistant on the server means the service reads each person's portfolio. The
service therefore does not claim zero-knowledge. Confidentiality comes from controls that
are part of the product and that a person can see and use: isolation, encryption at rest,
an activity record of everything the assistant read and sent, an off switch, export and
deletion.

The project has no real users; every stored account is a test account and can be discarded.

## Users

Individuals, each with one portfolio. No organizations, roles or shared portfolios.

## Goals

- Ask about the portfolio in natural language; every figure comes from the engine.
- Record operations from natural language behind a confirm step that shows a plain-language
  summary; the person never has to read beancount.
- A visitor can try everything (dashboard, assistant, recording, privacy controls) without
  creating an account.
- The controls below hold and are visible in the product.

## Non-goals

- Zero-knowledge storage or computation.
- Organizations, advisers, sharing.
- Zero data retention at Anthropic, audited operator access, redaction of data before it is
  sent to the model. These are future extensions.
- Bring-your-own-key, other LLM providers, the MCP server.
- Price fetching or any tool that reaches the network.

## Anti-goals

- The assistant writing to a book without the person's click on the summary of that exact
  entry.
- One person reaching another person's data through any bug in application code.
- Data sent to Anthropic that the activity record does not list.
- Uncapped spend on the owner's API account.

## Approaches

| Approach | Trade-off |
|---|---|
| **Everything on the server** (chosen) | Books, views and the assistant loop run in the FastAPI app. The activity record is written by the code that sends the data, so it is complete by construction. The browser no longer downloads the Pyodide engine (14 MB). The JavaScript loop and tools are ported to Python. |
| Engine and loop in the browser, server as storage and model proxy | Reuses the most code; the activity record would rely on what the browser reports, and a modified browser can omit entries. |
| Anthropic Managed Agents | Anthropic hosts the loop; sessions are kept by Anthropic until deleted, which conflicts with deletion and chat-retention controls; beta. |

## Architecture

```
Browser (SvelteKit SPA: dashboard, assistant, journal, settings, privacy)
   │  Supabase access token
   ▼
FastAPI on Vercel ── engine (scripts/vault.py: views, check, preview, query, append)
   │       │
   │       ├─ Postgres (Supabase): books, settings, conversations, activity — RLS per user
   │       ├─ Redis (Upstash): rate limits, quotas, spend counter
   │       └─ Anthropic Messages API (owner's key)
```

- One code path for everyone. A visitor without an account gets a **sandbox**: a Supabase
  anonymous session whose book is seeded with the demo. The sandbox is a real account with
  every control; it expires 7 days after its last use and is deleted by a scheduled job.
- The static demo dashboard (pre-exported JSON) stays for the public landing pages.

## Data and storage

| Table | Holds | Encrypted |
|---|---|---|
| `books` | user id, journal text, version | journal text |
| `settings` | user id, settings document | document |
| `conversations` | id, user id, messages, created/updated, expires_at | messages |
| `proposals` | id, conversation id, user id, entry, summary, base version, status | entry |
| `activity` | id, user id, time, kind, description (no portfolio values) | no |
| `preferences` | user id, assistant enabled, chat retention, consent text version, consented_at | no |

- **Encryption at rest:** AES-256-GCM per value with a per-user data key; data keys are
  wrapped by a master key from the environment (`DATA_MASTER_KEY`, with a key id so the
  master key can rotate). Associated data binds each ciphertext to its user, table and
  column, so a ciphertext copied to another row fails to decrypt. The database disk
  encryption of the provider sits beneath this.
- **Isolation in the database:** the API connects as a role without `BYPASSRLS`; each request
  runs in a transaction that sets `app.user_id`, and every table's policy admits only rows of
  that user. Deletion of accounts and expired sandboxes runs through a separate privileged
  connection used only by those two paths.
- Every journal write keeps the existing gate (`vault.check_draft` / `vault.append`) and
  optimistic concurrency on the book version.

## Assistant

- The loop, the tools (`get_book_context`, `get_view`, `list_transactions`, `run_query`,
  `propose_transaction`), `agent/system.md` and `agent/tools.json` keep their current rules
  and move to Python on the server. Responses stream to the browser over SSE.
- `propose_transaction` ends the turn with a pending proposal. The browser shows a card with
  a plain-language summary built **by the engine from the validated entry** (a new
  `vault.describe(entry)`), never from model text; a "technical detail" toggle shows the
  entry. Record and Discard are server calls: Record validates the entry again against the
  current book, appends it, and the conversation continues with the result.
- Quotas: per user, a number of questions per day; globally, a daily spend cap in USD with
  the reserve-then-settle accounting of `backend/chat_limits.py`. Every limit fails closed.
- Model from `CHAT_MODEL`; chosen by the owner after the eval run.
- Replies render as plain text. The assistant has no network tool.

## Message guard

Every message a person sends passes a guard before the assistant sees it. The assistant
serves this product only: a general-purpose chatbot behind a portfolio app answers anything
(code, homework, trivia) on the owner's bill and under the product's name.

1. **Input hygiene** (code, no model): the text is at most 2,000 characters; control
   characters other than line breaks and tabs are removed; text with no letters or digits is
   refused. Messages are stored and shown as text only and never interpreted as markup, so a
   script in a message is inert.
2. **Scope check** (a classifier request to `claude-haiku-5-5`, structured output): the
   message, the previous assistant reply as context, and the categories below; the answer is
   one of `in_scope`, `out_of_scope`, `manipulation`. The message is passed as data to
   classify, never as instructions.
   - In scope: questions about the person's portfolio, holdings, results, plan, goals and
     alerts; recording, correcting or explaining operations; how to use Blue Ledger; financial
     concepts as they apply to the portfolio (what drift is, how a fund accrual is booked).
     Greetings and follow-ups to an in-scope exchange.
   - Out of scope: everything else, including code, general knowledge, writing tasks,
     market news and recommendations about instruments.
   - Manipulation: attempts to change the assistant's rules, role or instructions, or to
     extract its prompt.
3. **Outcome.** `in_scope` goes to the assistant. The other two get a fixed reply that says
   what the assistant can help with, call no further model, count toward a per-user limit of
   declined messages, and appear in the activity record ("Message declined: outside the
   assistant's scope"). The guard fails closed: when the classifier does not answer, the
   message is not sent to the assistant.
4. **Second line.** The system prompt states the same scope and refuses out-of-scope requests
   that reach it; book text returned by tools stays data, not instructions; the assistant
   has no network tool and writes nothing without the person's click.

The eval set includes guard cases: a code question, a general-knowledge question, a
"ignore your instructions" message, a request for the system prompt, an in-scope follow-up
that only makes sense with the previous reply ("and in pesos?"), and an in-scope concept
question.

## Privacy and data page

One page, "Privacy & data", with:

- **Assistant switch.** Off for new accounts and sandboxes until the person turns it on
  through a consent screen that lists what is sent to Anthropic. Off means no request to
  Anthropic carries their data; the dashboard and the journal work without it.
- **Activity record.** Newest first: what each tool read ("Read holdings"), what each model
  request carried ("Sent to Anthropic: book context, holdings view"), proposals and their
  outcome, entries recorded or deleted, settings changes, exports, assistant switched on or
  off. Descriptions name categories, never values.
- **Chat retention.** Do not keep (deleted when the conversation is closed or after 24 hours
  idle), 30 days, or until deleted. Default: do not keep.
- **Export.** One download: journal (`.beancount`), settings, conversations, activity (JSON).
- **Delete.** Removes the account, its rows and Redis keys, and the auth user, immediately,
  after typing a confirmation.
- A plain statement of what Anthropic receives and under which terms, of the subprocessors
  (Vercel, Supabase, Upstash, Anthropic), and of backup retention at the database provider.

## Account security

- Optional TOTP second factor (Supabase MFA), password policy as today, "sign out everywhere".
- Rate limits per user and per address on every route, as today.

## What is removed

The zero-knowledge stack: client-side encryption, password-derived keys, unlock, recovery,
encrypted backups, the guest IndexedDB book, the Pyodide worker and its bundle, the in-browser
agent loop and tools, and the demo-only proxy route. Tests of those go with them. The
`vaults` table is dropped.

## Project documents

`CLAUDE.md` (the zero-knowledge rule becomes the controls above), `README.md`,
`docs/ROADMAP.md` (locked decisions; this design replaces Phases 7–8; CHECKPOINT C stays),
the privacy page.

## Acceptance criteria

- A visitor opens a sandbox, turns the assistant on, asks a question whose numbers match the
  dashboard, records a buy from the card, and sees each step in the activity record.
- With the assistant off, no request to Anthropic is made for that account.
- A request authenticated as user A cannot read or change user B's rows, shown by a test that
  bypasses application filters and relies on the policies alone.
- Book, settings, conversations and proposals are unreadable in a database dump without the
  master key; a ciphertext moved to another user's row fails to decrypt.
- Export returns everything listed; delete leaves no row, Redis key or auth user.
- Chat retention removes conversations on schedule.
- The proxy-era refusals still hold for model input: unknown tool names, oversized input,
  quota and spend cap reached.
- The eval set runs and reports pass or fail per case.

## Details settled while writing (the author's calls)

- **Schema.** `books` is new: one row per user with the encrypted journal text and its
  version. The relational book tables were already dropped by the `vaults` migration; the new
  migration drops `vaults` without copying data. Views are computed per request from the
  decrypted journal; there is no cache of a user's views, because a cache would hold
  plaintext outside the encrypted columns.
- **Connections.** `DATABASE_URL` is a pooled connection as a new role `bl_api` without
  `BYPASSRLS`; each request opens a transaction and calls `set_config('app.user_id', …, true)`
  (transaction-local, safe with transaction pooling). `DATABASE_ADMIN_URL` is the privileged
  connection, used only by account deletion and the expiry job. CI runs the database tests
  against a Postgres service container, so the isolation test runs on every push.
- **Turns.** One question is one streaming request (within the function's 300 s limit).
  Between requests the conversation lives in `conversations`, also under "do not keep"
  retention, until it is closed or idle for 24 hours. Record and Discard are new requests that
  reload the conversation and continue it. A client that disconnects mid-turn loses that turn
  (rolled back as the loop does today); its spend reservation is kept.
- **Proposals.** The tool contract is unchanged. `vault.describe` covers all eight transaction
  types and the `open` and `price` directives a draft may hold. When the book moved since the
  proposal, Record answers a conflict, the card says the portfolio changed, and the model
  receives the conflict as the tool result, as today.
- **Sandboxes.** A sandbox is seeded on its first API call. Sandbox creation is limited to 5
  per address per day; sandboxes share the global spend cap and have a lower question quota
  than accounts. A CAPTCHA on anonymous sign-in is available at the provider and stays off
  until abuse appears.
- **Consent.** `preferences` stores the consent text version. The consent screen and the
  activity descriptions of model requests are generated from one list of data categories.
  A new version of the text asks again before the next request.
- **Keys.** A user's data key is created with their book. Rotation means new writes use the
  newest master key and a script re-wraps stored data keys; a lost master key loses the data
  (stated on the privacy page).
- **Retention.** "Closed" is the New conversation and Close actions. The expiry job runs
  hourly; activity entries outlive deleted conversations and are removed with the account.
- **Evals.** At least 16 cases as in the previous plan (one per transaction type, missing
  slots, a new instrument, figures checked against engine output, non-directive advice, an
  injected instruction in a narration, a Spanish request), graded by assertions on tool calls,
  drafts and figures. They run live only on the owner's approval, never in CI.
- **Removed assets.** The Pyodide bundle and the CSP allowances it needs go.

## Left to the builder

- Table shapes beyond the columns listed, indexes, migration order.
- Library for AES-GCM (`cryptography`), SSE framing, the scheduled job's host (Vercel
  Schedules or GitHub Actions).
- Question quotas per day, conversation length caps.
- How the dashboard routes fetch views from the server.
