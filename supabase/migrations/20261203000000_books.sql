-- A book is one user's journal: its commodities, accounts, booked transactions and prices.
-- Every child row carries book_id; row-level security admits a row only when its book
-- belongs to auth.uid().
--
-- The tables are read-only for the API roles (`authenticated`, `anon`): every write goes
-- through the backend's validation gate, which connects as the database owner. A write
-- through PostgREST would skip that gate, so those roles hold no write privilege and the
-- policies cover SELECT only.

create table books (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null unique references auth.users (id) on delete cascade,
  title text not null,
  -- operating currencies and booking method, as beancount options
  options jsonb not null default '{}'::jsonb,
  -- contents of lenses.yaml
  lenses jsonb not null default '{}'::jsonb,
  -- bumped on every write to the book; keys the computed-view cache
  version bigint not null default 1,
  created_at timestamptz not null default now()
);

create table commodities (
  book_id uuid not null references books (id) on delete cascade,
  symbol text not null,
  name text,
  date date not null,
  primary key (book_id, symbol)
);

create table accounts (
  book_id uuid not null references books (id) on delete cascade,
  name text not null,
  open_date date not null,
  close_date date,
  currencies text[] not null default '{}',
  primary key (book_id, name)
);

-- Transactions are stored booked: every posting has its units, and a lot posting carries
-- the cost and acquisition date the booking resolved.
create table transactions (
  id bigint generated always as identity primary key,
  book_id uuid not null references books (id) on delete cascade,
  date date not null,
  flag text not null default '*',
  payee text,
  narration text not null default '',
  tags text[] not null default '{}',
  links text[] not null default '{}',
  created_at timestamptz not null default now()
);
create index transactions_book_date_idx on transactions (book_id, date);

create table postings (
  id bigint generated always as identity primary key,
  transaction_id bigint not null references transactions (id) on delete cascade,
  position smallint not null,
  account text not null,
  units numeric not null,
  currency text not null,
  cost numeric,
  cost_currency text,
  cost_date date,
  price numeric,
  price_currency text
);
create index postings_transaction_idx on postings (transaction_id);

create table prices (
  book_id uuid not null references books (id) on delete cascade,
  date date not null,
  commodity text not null,
  amount numeric not null,
  currency text not null,
  primary key (book_id, date, commodity, currency)
);
create index prices_book_date_idx on prices (book_id, date);

-- Units held per account and currency, from the stored postings alone.
create view account_balances with (security_invoker = true) as
select t.book_id, p.account, p.currency, sum(p.units) as units
from postings p
join transactions t on t.id = p.transaction_id
group by t.book_id, p.account, p.currency;

alter table books enable row level security;
alter table commodities enable row level security;
alter table accounts enable row level security;
alter table transactions enable row level security;
alter table postings enable row level security;
alter table prices enable row level security;

create policy books_owner on books
  for select to authenticated
  using (user_id = auth.uid());

create policy commodities_owner on commodities
  for select to authenticated
  using (exists (select 1 from books b where b.id = book_id and b.user_id = auth.uid()));

create policy accounts_owner on accounts
  for select to authenticated
  using (exists (select 1 from books b where b.id = book_id and b.user_id = auth.uid()));

create policy transactions_owner on transactions
  for select to authenticated
  using (exists (select 1 from books b where b.id = book_id and b.user_id = auth.uid()));

create policy postings_owner on postings
  for select to authenticated
  using (exists (
    select 1 from transactions t join books b on b.id = t.book_id
    where t.id = transaction_id and b.user_id = auth.uid()));

create policy prices_owner on prices
  for select to authenticated
  using (exists (select 1 from books b where b.id = book_id and b.user_id = auth.uid()));

-- Supabase's default privileges grant every API role full access to new objects in
-- `public`; reset them to: anon nothing, authenticated read-only.
revoke all on books, commodities, accounts, transactions, postings, prices, account_balances
  from anon, authenticated;
revoke all on all sequences in schema public from anon, authenticated;
grant select on books, commodities, accounts, transactions, postings, prices, account_balances
  to authenticated;
