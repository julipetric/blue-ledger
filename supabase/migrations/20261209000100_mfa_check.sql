-- Lets the API ask whether a user has a verified second factor.
--
-- `auth.mfa_factors` belongs to Supabase Auth and is not readable by `bl_api`. The function
-- runs with its owner's rights, reads only whether a verified factor exists for the given
-- user and returns that boolean. Its search path is empty so every name is schema-qualified.
--
-- Only `bl_api` may call it: `anon` and `authenticated` could otherwise ask, through the
-- Supabase REST API, whether any user id has a second factor.

create function public.has_verified_factor(uid uuid) returns boolean
language sql stable security definer
set search_path = ''
as $$
  select exists (
    select 1 from auth.mfa_factors
    where user_id = uid and status = 'verified'
  )
$$;

revoke all on function public.has_verified_factor(uuid) from public;
revoke all on function public.has_verified_factor(uuid) from anon, authenticated;
grant execute on function public.has_verified_factor(uuid) to bl_api;
