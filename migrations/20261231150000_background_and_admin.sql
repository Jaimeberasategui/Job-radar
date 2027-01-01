-- Searches run apart from the pages (radar/cloud.py), so what each one is doing has to be where every copy of the app can read it.
-- And what the admin page needs: costs, activity, limits of one person, and a switch to pause everything. Only the app's server reads
-- or writes any of this. No CV, answer or job is kept here.

alter table public.usage drop constraint usage_kind_check;
alter table public.usage add constraint usage_kind_check check (kind in ('run', 'init', 'add', 'more'));
alter table public.usage
  add column slug     text,
  add column state    text not null default 'done' check (state in ('queued', 'running', 'done', 'failed')),
  add column beat     timestamptz,  -- when it last gave a sign of life
  add column finished timestamptz,
  add column lines    jsonb not null default '[]',  -- which steps it has started and finished
  add column error    text,
  add column usd      numeric not null default 0,
  add column credits  int not null default 0;
create index usage_slug_idx on public.usage (slug, id);
create unique index usage_one_at_a_time on public.usage (slug) where state in ('queued', 'running');

create table public.events (
  id       bigint generated always as identity primary key,
  owner_id text not null references auth."user"(id) on delete cascade,
  kind     text not null check (kind in ('open', 'cv', 'saved', 'applied', 'replied', 'interview', 'offer')),
  at       timestamptz not null default now()
);
create index events_at_idx on public.events (at);
create index events_owner_idx on public.events (owner_id);
alter table public.events enable row level security;

create table public.limits (  -- when somebody may do more or less than the usual
  owner_id text not null references auth."user"(id) on delete cascade,
  kind     text not null check (kind in ('run', 'init', 'add')),
  most     int not null check (most between 0 and 1000),
  primary key (owner_id, kind)
);
alter table public.limits enable row level security;

create table public.settings (
  name  text primary key,
  value text not null
);
alter table public.settings enable row level security;

alter table public.invites add column note text;

grant select, insert, update, delete on public.events, public.limits, public.settings to service_role;

create or replace function public.radar_left(p_owner text, p_kind text, p_of int) returns jsonb
  language plpgsql stable set search_path = ''
as $$
declare
  good int; tried int; first_good timestamptz; first_any timestamptz; n int; most_ int;
begin
  most_ := coalesce((select most from public.limits where owner_id = p_owner and kind = p_kind), p_of);
  select count(*) filter (where not failed), count(*), min(at) filter (where not failed), min(at)
    into good, tried, first_good, first_any
    from public.usage where owner_id = p_owner and kind = p_kind and at > now() - interval '7 days';
  n := case when tried >= most_ * 2 + 2 then 0 else greatest(0, most_ - good) end;
  return jsonb_build_object('left', n, 'of', most_,
    'next', case when n = 0 and most_ > 0 then extract(epoch from coalesce(first_good, first_any) + interval '7 days') end);
end $$;

create or replace function public.radar_spend(p_owner text, p_slug text, p_kind text, p_of int, p_all int, p_take boolean) returns jsonb
  language plpgsql set search_path = ''
as $$
declare
  o text; l jsonb; made bigint;
begin
  perform pg_advisory_xact_lock(hashtext('radar_usage'));
  o := coalesce(p_owner, (select owner_id from public.searches where slug = p_slug));
  if o is null then return jsonb_build_object('limit', 'nobody'); end if;
  if exists (select 1 from public.settings where name = 'paused' and value = '1') then return jsonb_build_object('limit', 'paused'); end if;
  l := public.radar_left(o, p_kind, p_of);
  if (l->>'left')::int = 0 then return jsonb_build_object('limit', 'person', 'left', l); end if;
  if p_kind = 'run' and (select count(*) from public.usage where kind = 'run' and at > now() - interval '1 day') >= p_all then
    return jsonb_build_object('limit', 'all');
  end if;
  if p_take then insert into public.usage (owner_id, kind) values (o, p_kind) returning id into made; end if;
  return jsonb_build_object('use', made);
end $$;

-- Start something for a person: one thing at a time. One that gave no sign of life for 3 minutes has stopped, and is given back.
-- Returns what radar_spend does, or {limit: 'busy'}.
create function public.radar_begin(p_slug text, p_kind text, p_of int, p_all int) returns jsonb
  language plpgsql set search_path = ''
as $$
declare
  got jsonb; o text; made bigint;
begin
  perform pg_advisory_xact_lock(hashtext('radar_usage'));
  update public.usage set state = 'failed', failed = true, finished = now(), error = 'It stopped without saying why.'
    where state in ('queued', 'running') and beat < now() - interval '3 minutes';
  if exists (select 1 from public.usage where slug = p_slug and state in ('queued', 'running')) then
    return jsonb_build_object('limit', 'busy');
  end if;
  if p_kind = 'more' then  -- more roles of a search they already had: not counted
    o := (select owner_id from public.searches where slug = p_slug);
    if o is null then return jsonb_build_object('limit', 'nobody'); end if;
    insert into public.usage (owner_id, kind) values (o, p_kind) returning id into made;
  else
    got := public.radar_spend(null, p_slug, p_kind, p_of, p_all, true);
    if got->>'use' is null then return got; end if;
    made := (got->>'use')::bigint;
  end if;
  update public.usage set slug = p_slug, state = 'queued', beat = now() where id = made;
  return jsonb_build_object('use', made);
end $$;

revoke execute on function public.radar_begin(text, text, int, int) from public, anon, authenticated;
grant execute on function public.radar_begin(text, text, int, int) to service_role;
