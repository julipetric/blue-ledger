# Zero-knowledge books: encrypted at rest, computed in the browser

> **Status: superseded** by [2026-12-05-server-assistant-and-trust-design.md](2026-12-05-server-assistant-and-trust-design.md). Kept as a design record; it does not describe the current product.

Status: superseded by 2026-12-05-server-assistant-and-trust-design.md.

## Intent

The service stores a signed-in user's portfolio without being able to read it. The book, the
settings and every computed number exist in plain form only in the user's browser. The
server holds ciphertext, an encrypted copy of the key that opens it, and the account's email.
Nobody with access to the servers, the database, the backups or the logs can read a book,
the operator included.

Non-goals: account recovery without the password (by design there is none), sharing a book,
server-side features that need the plain book (price fetching, an LLM agent reading the
book). The public demo, whose data is fictional, keeps its server-side endpoints.

## Feasibility

The engine is Python (beancount, beanquery, `scripts/*`). Pyodide (CPython on WebAssembly)
runs it unchanged: beancount 3.2's C parser is published as a Pyodide wheel
(`beancount-wasm` on npm), the rest are pure-Python wheels. On the demo book every view
computed in Pyodide matches the native engine byte for byte (11 of 11 views), in about
2.5 s on first run.

## Keys

```
password ─┐
email ────┴─ Argon2id (m = 64 MiB, t = 3, p = 1; salt = SHA-256("blue-ledger:" + lowercase email))
              └─ master key (32 bytes, never leaves the browser, never stored)
                   ├─ HKDF-SHA256 "blue-ledger auth" ─ auth secret → the Supabase password
                   └─ HKDF-SHA256 "blue-ledger wrap" ─ wrapping key (AES-256-GCM)
user key: 32 random bytes made at sign-up (AES-256-GCM); stored only wrapped by the wrapping key
```

- Supabase Auth receives the auth secret, never the password, so Supabase cannot derive the
  wrapping key. Signing in proves the password without revealing it.
- The user key encrypts every stored blob. A password change re-wraps the user key; the data
  is not re-encrypted.
- Every blob is `v1.` + base64url(12-byte IV ‖ AES-GCM ciphertext), with additional
  authenticated data `"<user id>:<purpose>"` (`book`, `settings`, `key`; `key` is the wrapped
  user key), so the server cannot swap blobs between users or purposes without the decryption
  failing. The user id is the one of the verified Supabase session.
- The server holds enough to test password guesses offline (the wrapped key, the stored
  sign-in secret): each guess costs one Argon2id evaluation. The client therefore requires
  at least 12 characters and refuses the email, single-class passwords under 16 characters and
  a built-in list of very common passwords. The server can also serve an older copy of the
  encrypted data or delete it; it cannot read or alter it undetected.
- The KDF parameters are constants of the client and are stored next to the wrapped key, so a
  future client can recognise and upgrade old parameters.
- The user key lives in memory only. A reload with a valid session shows an "Unlock" screen
  that asks for the password again.
- A forgotten password cannot be recovered. "Forgot password" resets the account through
  Supabase's email flow and deletes the encrypted book: the user starts over.

## Storage

Postgres (`supabase/migrations/`): the relational book tables are replaced by one table.

| table | columns |
|---|---|
| `vaults` | `user_id uuid pk → auth.users on delete cascade`, `kdf jsonb`, `wrapped_key text`, `book text null` (ciphertext), `book_version bigint default 0`, `book_bytes int default 0`, `created_at`, `updated_at` |

RLS allows a user to select only their row; `anon` and `authenticated` hold no write grant
(writes go through the API, which enforces sizes and versions).

Redis: `bl:settings:{user_id}` holds the settings document's ciphertext;
`bl:rate:{user_or_ip}:{minute}` the rate limits. Nothing in Redis is readable either.

## Engine contract (`scripts/vault.py`, pure functions, JSON in and out)

A book is one beancount text (options, opens, commodities, prices, transactions; no
`include`). The settings document is the one `scripts/settings.py` validates.

- `seed(kind)` → beancount text for `"demo"` (the demo ledger flattened, booked lots
  printed with their cost and date) or `"empty"` (options and the demo's lens currencies only).
- `check_draft(journal, draft)` → list of error strings, empty when the draft may be
  appended. The rules are the server gate's: transactions, prices and opens only; no
  `include`, `option`, `plugin`, tag or metadata stacks; the combined book loads without
  errors; every held commodity has a price path to the planning lens; caps of 5,000
  transactions, 1,000 accounts and commodities, 100,000 prices. Errors name draft lines.
- `append(journal, draft)` → the new journal text; raises `DraftRejected(errors)`.
- `settings(journal, document | None)` → `{settings, choices}`: the stored document, else the
  default derived from the book (the demo plan for a demo book).
- `validate_settings(journal, document)` → the normalised document; raises `SettingsError`.
- `views(journal, document | None)` → `{name: body}` for every view of `scripts/views.py`
  except `history`, valued at the book's latest price date.
- `transactions(journal, limit=50, before=None, account=None)` → `{items, next}` in the shape
  the journal page reads; `id` is the transaction's 1-based position in the journal.

The browser calls these through one entry point, `vault.call(name, json_args) -> json`.

## API (`/api/me/*`, Bearer token, 60 requests a minute)

- Tokens of anonymous Supabase users are refused on every route with 403.
- `GET /api/me` → `{user: {id, email}, vault: {kdf, wrapped_key, previous_wrapped_key | null,
  book_version, book_bytes} | null}`. The client treats a vault as absent only when this
  answers 200 with `vault: null`; any other outcome is an error to retry, never a reason to
  create a vault.
- `POST /api/me/vault` `{kdf, wrapped_key}` → 201 with the vault; 409 when a vault already
  exists (creation never overwrites; the client then unlocks that vault). It first deletes the
  user's settings blob, because a blob encrypted under another vault's key cannot be decrypted;
  when that delete fails the answer is 503 and no vault is created.
- `PUT /api/me/vault` `{kdf, wrapped_key, expected_wrapped_key, previous_wrapped_key | null}` →
  200 with the vault. It is a compare-and-set on the stored `wrapped_key`: 409 when that is not
  `expected_wrapped_key`, 404 without a vault. `previous_wrapped_key` is stored as given (null
  clears it); all three key fields share the format and size checks of `wrapped_key`. A password
  change stores the new wrapped key with the old one as `previous_wrapped_key`, then updates the
  sign-in secret, then clears the previous key (or restores the old one when the update fails);
  sign-in and unlock repair a change that stopped half-way.
- `GET /api/me/book` → `{version, ciphertext}`; 404 without a book.
- `PUT /api/me/book` `{ciphertext, base_version}` → `{version}`; 409 when `base_version` is not
  the stored version; 413 above 4 MiB.
- `DELETE /api/me/book` → 204; deletes the book and the settings blob.
- `DELETE /api/me/vault` → 204; deletes the vault row and the settings blob.
- `GET /api/me/settings` → `{ciphertext | null}`; `PUT /api/me/settings` `{ciphertext}` (≤ 64 KiB).
- The server checks only that ciphertexts are well-formed (`v1.` + base64url) and within size.

The anonymous demo routes (`GET /api/{view}`, `POST /api/compute`, `GET /api/config`) stay.

## Browser

- `lib/crypto.js`: WebCrypto (HKDF, AES-GCM) and Argon2id from `hash-wasm`.
- `lib/engine.js`: a Web Worker that loads Pyodide and the engine from the site itself
  (`/engine/`: Pyodide core, pinned wheels checked against SHA-256 at build time, and the
  engine's `.py` files copied from `scripts/`), so no third party serves code that sees the
  plain book.
- Guests have no account: their book lives in this browser's IndexedDB and never leaves it.
- Sign-up, sign-in, unlock, change password, forgot password, delete account.
- Export: an encrypted backup (`.json`: KDF parameters, wrapped key, ciphertexts; opens with
  the password it was made with) and a plain `.beancount` file of the journal. Import of an
  encrypted backup.

## What the server still sees

The email, when the account and each blob were created and changed, blob sizes, the number of
requests and the IP addresses that make them. The browser runs code the site serves, so a
compromised deployment could serve code that leaks the password; the code is open source and
its assets are pinned by hash, which is the same trust model as any web password manager.

## Decisions (made on the owner's behalf; alternatives kept for the report)

1. Compute in the browser with the same Python engine (Pyodide) — alternatives: decrypt on
   the server per request with a key the client sends (not zero-knowledge: the server sees
   the plain book while computing); rewrite the engine in TypeScript or use rustledger's
   WASM build (a second engine to keep in parity); confidential computing enclaves (not
   available on Vercel, and the client must verify attestation).
2. One encrypted blob per book — alternative: encrypted rows per transaction (smaller
   writes, but row counts and dates leak, and booking needs the whole book anyway).
3. Supabase password = a secret derived from the master key — alternative: a separate vault
   passphrase (two secrets for the user to keep).
4. Guests are local-only — alternative: anonymous accounts with a device key (an account
   that can never be reopened from another device adds nothing).
5. Magic-link sign-in is removed: a link proves the email, not the password, and cannot
   open the vault.
