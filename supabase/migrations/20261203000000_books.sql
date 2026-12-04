-- A book is one user's journal: its commodities, accounts, booked transactions and prices.
-- Every child row carries book_id; row-level security admits a row only when its book
-- belongs to auth.uid().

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
  for all to authenticated
  using (user_id = auth.uid())
  with check (user_id = auth.uid());

create policy commodities_owner on commodities
  for all to authenticated
  using (exists (select 1 from books b where b.id = book_id and b.user_id = auth.uid()))
  with check (exists (select 1 from books b where b.id = book_id and b.user_id = auth.uid()));

create policy accounts_owner on accounts
  for all to authenticated
  using (exists (select 1 from books b where b.id = book_id and b.user_id = auth.uid()))
  with check (exists (select 1 from books b where b.id = book_id and b.user_id = auth.uid()));

create policy transactions_owner on transactions
  for all to authenticated
  using (exists (select 1 from books b where b.id = book_id and b.user_id = auth.uid()))
  with check (exists (select 1 from books b where b.id = book_id and b.user_id = auth.uid()));

create policy postings_owner on postings
  for all to authenticated
  using (exists (
    select 1 from transactions t join books b on b.id = t.book_id
    where t.id = transaction_id and b.user_id = auth.uid()))
  with check (exists (
    select 1 from transactions t join books b on b.id = t.book_id
    where t.id = transaction_id and b.user_id = auth.uid()));

create policy prices_owner on prices
  for all to authenticated
  using (exists (select 1 from books b where b.id = book_id and b.user_id = auth.uid()))
  with check (exists (select 1 from books b where b.id = book_id and b.user_id = auth.uid()));

grant select, insert, update, delete on books, commodities, accounts, transactions, postings, prices
  to authenticated;
grant select on account_balances to authenticated;
grant usage, select on all sequences in schema public to authenticated;
