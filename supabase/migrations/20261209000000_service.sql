-- WARNING: this migration drops `vaults` and every row in it. Books stored there are
-- discarded; take a dump first if any of them matter.
--
-- Per-user tables of the service. Sensitive columns (`books.journal`, `books.data_key`,
-- `settings.document`, `conversations.messages`, `proposals.entry`, `proposals.summary`) hold values the backend
-- encrypts before storing; the database sees opaque text.
--
-- The backend connects as `bl_api`, a role without BYPASSRLS, and each request sets
-- `app.user_id` inside its transaction. Every table carries `user_id`, row-level security is
-- enabled and forced, and one policy admits a row only when its `user_id` equals that
-- setting. An unset or empty setting matches no row, for reads and writes alike.
--
-- `bl_api` holds select/insert/update/delete on these tables and usage on their sequences,
-- nothing else. `anon` and `authenticated` hold nothing: the tables are not reachable
-- through the Supabase REST API.

drop table if exists vaults cascade;
drop function if exists vaults_touch();

do $$
begin
  if not exists (select 1 from pg_roles where rolname = 'bl_api') then
    create role bl_api nologin;
  end if;
end
$$;

-- One book per user: the wrapped data key, the encrypted journal and the optimistic-
-- concurrency counter every write compares and increments.
create table books (
  user_id uuid primary key references auth.users (id) on delete cascade,
  data_key text,
  journal text,
  version bigint not null default 0,
  kind text check (kind in ('demo', 'empty')),
  updated_at timestamptz not null default now()
);

create table settings (
  user_id uuid primary key references auth.users (id) on delete cascade,
  document text
);

-- Assistant consent and retention. `retention` is `none` (the conversation ends when it is
-- closed or after 24 hours idle), `30d` or `forever`.
create table preferences (
  user_id uuid primary key references auth.users (id) on delete cascade,
  assistant_enabled boolean not null default false,
  retention text not null default 'none' check (retention in ('none', '30d', 'forever')),
  consent_version int,
  consented_at timestamptz,
  sandbox boolean not null default false,
  last_used_at timestamptz
);

-- `(id, user_id)` is unique so a proposal can reference its conversation together with its
-- owner: a proposal cannot attach to another user's conversation.
create table conversations (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users (id) on delete cascade,
  messages text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  expires_at timestamptz,
  unique (id, user_id)
);
create index conversations_user_idx on conversations (user_id);
create index conversations_expiry_idx on conversations (expires_at) where expires_at is not null;

create table proposals (
  id uuid primary key default gen_random_uuid(),
  conversation_id uuid not null,
  user_id uuid not null references auth.users (id) on delete cascade,
  tool_use_id text not null,
  entry text,
  summary text,
  base_version bigint,
  status text not null default 'pending' check (status in ('pending', 'recorded', 'discarded', 'conflict')),
  created_at timestamptz not null default now(),
  foreign key (conversation_id, user_id) references conversations (id, user_id) on delete cascade
);
create index proposals_conversation_idx on proposals (conversation_id);
create index proposals_user_idx on proposals (user_id);

-- What the account did, by category; descriptions never carry values.
create table activity (
  id bigint generated always as identity primary key,
  user_id uuid not null references auth.users (id) on delete cascade,
  at timestamptz not null default now(),
  kind text not null,
  description text not null
);
create index activity_user_at_idx on activity (user_id, at desc);

alter table books enable row level security;
alter table settings enable row level security;
alter table preferences enable row level security;
alter table conversations enable row level security;
alter table proposals enable row level security;
alter table activity enable row level security;

alter table books force row level security;
alter table settings force row level security;
alter table preferences force row level security;
alter table conversations force row level security;
alter table proposals force row level security;
alter table activity force row level security;

create policy books_owner on books
  using (user_id = nullif(current_setting('app.user_id', true), '')::uuid)
  with check (user_id = nullif(current_setting('app.user_id', true), '')::uuid);
create policy settings_owner on settings
  using (user_id = nullif(current_setting('app.user_id', true), '')::uuid)
  with check (user_id = nullif(current_setting('app.user_id', true), '')::uuid);
create policy preferences_owner on preferences
  using (user_id = nullif(current_setting('app.user_id', true), '')::uuid)
  with check (user_id = nullif(current_setting('app.user_id', true), '')::uuid);
create policy conversations_owner on conversations
  using (user_id = nullif(current_setting('app.user_id', true), '')::uuid)
  with check (user_id = nullif(current_setting('app.user_id', true), '')::uuid);
create policy proposals_owner on proposals
  using (user_id = nullif(current_setting('app.user_id', true), '')::uuid)
  with check (user_id = nullif(current_setting('app.user_id', true), '')::uuid);
create policy activity_owner on activity
  using (user_id = nullif(current_setting('app.user_id', true), '')::uuid)
  with check (user_id = nullif(current_setting('app.user_id', true), '')::uuid);

-- Supabase's default privileges grant every API role full access to new objects in
-- `public`; reset them to: anon and authenticated nothing, bl_api the data privileges.
revoke all on books, settings, preferences, conversations, proposals, activity
  from anon, authenticated;
revoke all on all sequences in schema public from anon, authenticated;

grant usage on schema public to bl_api;
grant select, insert, update, delete on books, settings, preferences, conversations, proposals, activity
  to bl_api;
grant usage on all sequences in schema public to bl_api;
