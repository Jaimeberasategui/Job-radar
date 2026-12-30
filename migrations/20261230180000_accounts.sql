-- Whose results are whose, invitations, and how much each person may search.
-- The app's server is the only one that writes here: it signs its requests and runs as service_role (radar/accounts.py).
-- A signed-in person can read one thing: the list of their own searches. Everything else has no grant and no policy, so the
-- data API refuses it, also to someone who calls it directly with the public key.

create table public.searches (
  slug       text primary key,  -- the folder with this person's CV and results
  owner_id   text not null references auth."user"(id) on delete cascade,
  created_at timestamptz not null default now()
);
create index searches_owner_idx on public.searches (owner_id);
alter table public.searches enable row level security;
create policy "searches_select_own" on public.searches for select to authenticated using ((select auth.uid()) = owner_id);
grant select on public.searches to authenticated;

create table public.usage (
  id       bigint generated always as identity primary key,
  owner_id text references auth."user"(id) on delete set null,  -- still counts for the day after an account is closed
  kind     text not null check (kind in ('run', 'init', 'add')),
  at       timestamptz not null default now(),
  failed   boolean not null default false
);
create index usage_owner_idx on public.usage (owner_id, kind, at);
create index usage_at_idx on public.usage (kind, at);
alter table public.usage enable row level security;

create table public.invites (
  code    text primary key,  -- SHA-256 of the code in the link
  expires timestamptz not null,
  used_at timestamptz
);
alter table public.invites enable row level security;

create table public.tries (
  who text not null,
  at  timestamptz not null default now()
);
create index tries_idx on public.tries (who, at);
alter table public.tries enable row level security;

grant select, insert, update, delete on public.searches, public.usage, public.invites, public.tries to service_role;

-- What a person has left of one kind in 7 days: {left, of, next}. Failed ones are given back, but not without end: they cost money too.
create function public.radar_left(p_owner text, p_kind text, p_of int) returns jsonb
  language plpgsql stable set search_path = ''
as $$
declare
  good int; tried int; first_good timestamptz; first_any timestamptz; n int;
begin
  select count(*) filter (where not failed), count(*), min(at) filter (where not failed), min(at)
    into good, tried, first_good, first_any
    from public.usage where owner_id = p_owner and kind = p_kind and at > now() - interval '7 days';
  n := case when tried >= p_of * 2 + 2 then 0 else greatest(0, p_of - good) end;
  return jsonb_build_object('left', n, 'of', p_of,
    'next', case when n = 0 then extract(epoch from coalesce(first_good, first_any) + interval '7 days') end);
end $$;

-- Take one, or with p_take false only ask whether one could be taken. One at a time, so two requests can't both take the last one.
-- Returns {use: id}, {limit: 'person', left: {...}}, {limit: 'all'} or {limit: 'nobody'}.
create function public.radar_spend(p_owner text, p_slug text, p_kind text, p_of int, p_all int, p_take boolean) returns jsonb
  language plpgsql set search_path = ''
as $$
declare
  o text; l jsonb; made bigint;
begin
  perform pg_advisory_xact_lock(hashtext('radar_usage'));
  o := coalesce(p_owner, (select owner_id from public.searches where slug = p_slug));
  if o is null then return jsonb_build_object('limit', 'nobody'); end if;
  l := public.radar_left(o, p_kind, p_of);
  if (l->>'left')::int = 0 then return jsonb_build_object('limit', 'person', 'left', l); end if;
  if p_kind = 'run' and (select count(*) from public.usage where kind = 'run' and at > now() - interval '1 day') >= p_all then
    return jsonb_build_object('limit', 'all');
  end if;
  if p_take then insert into public.usage (owner_id, kind) values (o, p_kind) returning id into made; end if;
  return jsonb_build_object('use', made);
end $$;

-- Slows down guessing: 10 tries for an email or 50 from one address in 15 minutes. False when there were too many.
create function public.radar_try(p_email text, p_address text) returns boolean
  language plpgsql set search_path = ''
as $$
begin
  perform pg_advisory_xact_lock(hashtext('radar_tries'));
  delete from public.tries where at < now() - interval '15 minutes';
  if (select count(*) from public.tries where who = p_email) >= 10 or (select count(*) from public.tries where who = p_address) >= 50 then
    return false;
  end if;
  insert into public.tries (who) values (p_email), (p_address);
  return true;
end $$;

revoke execute on function public.radar_left(text, text, int), public.radar_spend(text, text, text, int, int, boolean), public.radar_try(text, text)
  from public, anon, authenticated;
grant execute on function public.radar_left(text, text, int), public.radar_spend(text, text, text, int, int, boolean), public.radar_try(text, text)
  to service_role;
