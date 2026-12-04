-- WARNING: this migration drops the relational book tables (accounts, commodities, books,
-- postings, prices, transactions) and every row in them. Books stored before it are
-- discarded; take a dump first if any of them matter.
--
-- A vault is one user's encrypted book: the server stores ciphertext and the user's key
-- wrapped by a key only the user's password derives, and cannot read either.
--
-- The relational book tables of the previous schema are gone; their data was plain text and
-- has no place in a zero-knowledge store.
--
-- `book_version` is the optimistic-concurrency counter of the book: every write to the book
-- (including deleting it) increments it, and a write names the version it was based on.
-- `book_bytes` is the ciphertext's length, so sizes are visible without reading the blob.
--
-- The table is read-only for the API roles (`authenticated`, `anon`): every write goes
-- through the backend, which checks sizes, formats and versions and connects as the database
-- owner. The policy covers SELECT only.

drop view if exists account_balances;
drop table if exists postings, transactions, prices, accounts, commodities, books cascade;

create table vaults (
  user_id uuid primary key references auth.users (id) on delete cascade,
  -- Argon2id parameters the wrapping key was derived with: {alg, m, t, p, v}
  kdf jsonb not null check (jsonb_typeof(kdf) = 'object' and octet_length(kdf::text) <= 1024),
  -- the user key, AES-GCM wrapped; "v1." + base64url
  wrapped_key text not null check (octet_length(wrapped_key) <= 1024),
  -- the wrapped key before the last re-wrap, kept so the client can recover from an
  -- interrupted password change; null when there is none
  previous_wrapped_key text check (octet_length(previous_wrapped_key) <= 1024),
  -- the book's ciphertext; "v1." + base64url; null until the first write
  book text check (octet_length(book) <= 4194304),
  book_version bigint not null default 0,
  book_bytes int not null default 0 check (book_bytes >= 0),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create function vaults_touch() returns trigger
language plpgsql
as $$
begin
  new.updated_at = now();
  return new;
end
$$;

create trigger vaults_touch before update on vaults
  for each row execute function vaults_touch();

alter table vaults enable row level security;

create policy vaults_owner on vaults
  for select to authenticated
  using (user_id = auth.uid());

-- Supabase's default privileges grant every API role full access to new objects in
-- `public`; reset them to: anon nothing, authenticated read-only.
revoke all on vaults from anon, authenticated;
grant select on vaults to authenticated;
