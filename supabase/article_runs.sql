create extension if not exists pgcrypto;

create or replace function public.set_updated_at()
returns trigger
language plpgsql
as $$
begin
  new.updated_at = now();
  return new;
end;
$$;

create table if not exists public.user_profiles (
  id uuid primary key references auth.users(id) on delete cascade,
  email text not null,
  display_name text,
  avatar_url text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists user_profiles_email_idx
  on public.user_profiles (email);

drop trigger if exists trg_user_profiles_updated_at on public.user_profiles;
create trigger trg_user_profiles_updated_at
before update on public.user_profiles
for each row execute function public.set_updated_at();

create or replace function public.handle_new_user()
returns trigger
language plpgsql
security definer
set search_path = public
as $$
begin
  insert into public.user_profiles (id, email, display_name, avatar_url)
  values (
    new.id,
    coalesce(new.email, ''),
    coalesce(new.raw_user_meta_data ->> 'display_name', split_part(coalesce(new.email, ''), '@', 1), '用户'),
    new.raw_user_meta_data ->> 'avatar_url'
  )
  on conflict (id) do update
    set email = excluded.email,
        display_name = coalesce(excluded.display_name, public.user_profiles.display_name),
        avatar_url = coalesce(excluded.avatar_url, public.user_profiles.avatar_url),
        updated_at = now();

  return new;
end;
$$;

drop trigger if exists on_auth_user_created on auth.users;
create trigger on_auth_user_created
after insert on auth.users
for each row execute function public.handle_new_user();

insert into public.user_profiles (id, email, display_name, avatar_url)
select
  id,
  coalesce(email, ''),
  coalesce(raw_user_meta_data ->> 'display_name', split_part(coalesce(email, ''), '@', 1), '用户'),
  raw_user_meta_data ->> 'avatar_url'
from auth.users
on conflict (id) do update
  set email = excluded.email,
      display_name = coalesce(excluded.display_name, public.user_profiles.display_name),
      avatar_url = coalesce(excluded.avatar_url, public.user_profiles.avatar_url),
      updated_at = now();

alter table public.user_profiles enable row level security;

drop policy if exists "user_profiles_select_own" on public.user_profiles;
create policy "user_profiles_select_own"
on public.user_profiles
for select
using (auth.uid() = id);

drop policy if exists "user_profiles_insert_own" on public.user_profiles;
create policy "user_profiles_insert_own"
on public.user_profiles
for insert
with check (auth.uid() = id);

drop policy if exists "user_profiles_update_own" on public.user_profiles;
create policy "user_profiles_update_own"
on public.user_profiles
for update
using (auth.uid() = id)
with check (auth.uid() = id);

drop policy if exists "user_profiles_delete_own" on public.user_profiles;
create policy "user_profiles_delete_own"
on public.user_profiles
for delete
using (auth.uid() = id);

create table if not exists public.article_runs (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references public.user_profiles(id) on delete cascade,
  run_id text not null,
  title text,
  topic text,
  prompt text,
  mode text not null default 'auto',
  status text not null default 'initialized',
  publish boolean not null default false,
  theme text,
  lang text,
  target_words integer,
  max_iters integer,
  enable_search boolean not null default false,
  enable_diagram boolean not null default true,
  auto_title boolean not null default false,
  source_filename text,
  cover_filename text,
  final_path text,
  outline_markdown text,
  final_markdown text,
  publish_result jsonb,
  error_message text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint article_runs_user_run_unique unique (user_id, run_id),
  constraint article_runs_mode_check check (mode in ('auto', 'interactive'))
);

do $$
begin
  if exists (
    select 1
    from information_schema.table_constraints
    where table_schema = 'public'
      and table_name = 'article_runs'
      and constraint_name = 'article_runs_user_id_fkey'
  ) then
    alter table public.article_runs drop constraint article_runs_user_id_fkey;
  end if;

  alter table public.article_runs
    add constraint article_runs_user_id_fkey
    foreign key (user_id) references public.user_profiles(id) on delete cascade;
exception
  when duplicate_object then
    null;
end;
$$;

create index if not exists article_runs_user_created_idx
  on public.article_runs (user_id, created_at desc);

create index if not exists article_runs_status_idx
  on public.article_runs (status);

drop trigger if exists trg_article_runs_updated_at on public.article_runs;
create trigger trg_article_runs_updated_at
before update on public.article_runs
for each row execute function public.set_updated_at();

alter table public.article_runs enable row level security;

drop policy if exists "article_runs_select_own" on public.article_runs;
create policy "article_runs_select_own"
on public.article_runs
for select
using (auth.uid() = user_id);

drop policy if exists "article_runs_insert_own" on public.article_runs;
create policy "article_runs_insert_own"
on public.article_runs
for insert
with check (auth.uid() = user_id);

drop policy if exists "article_runs_update_own" on public.article_runs;
create policy "article_runs_update_own"
on public.article_runs
for update
using (auth.uid() = user_id)
with check (auth.uid() = user_id);

drop policy if exists "article_runs_delete_own" on public.article_runs;
create policy "article_runs_delete_own"
on public.article_runs
for delete
using (auth.uid() = user_id);

create table if not exists public.article_run_nodes (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references public.user_profiles(id) on delete cascade,
  run_id text not null,
  node_id text not null,
  node_name text,
  output_type text,
  iteration integer,
  status text not null default 'pending',
  message text,
  output_markdown text,
  output_path text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint article_run_nodes_user_run_node_unique unique (user_id, run_id, node_id),
  constraint article_run_nodes_status_check check (status in ('pending', 'running', 'waiting', 'completed', 'skipped', 'error'))
);

do $$
begin
  alter table public.article_run_nodes
    add constraint article_run_nodes_run_fkey
    foreign key (user_id, run_id) references public.article_runs(user_id, run_id) on delete cascade;
exception
  when duplicate_object then
    null;
end;
$$;

create index if not exists article_run_nodes_user_run_idx
  on public.article_run_nodes (user_id, run_id, created_at asc);

create index if not exists article_run_nodes_status_idx
  on public.article_run_nodes (status);

drop trigger if exists trg_article_run_nodes_updated_at on public.article_run_nodes;
create trigger trg_article_run_nodes_updated_at
before update on public.article_run_nodes
for each row execute function public.set_updated_at();

alter table public.article_run_nodes enable row level security;

drop policy if exists "article_run_nodes_select_own" on public.article_run_nodes;
create policy "article_run_nodes_select_own"
on public.article_run_nodes
for select
using (auth.uid() = user_id);

drop policy if exists "article_run_nodes_insert_own" on public.article_run_nodes;
create policy "article_run_nodes_insert_own"
on public.article_run_nodes
for insert
with check (auth.uid() = user_id);

drop policy if exists "article_run_nodes_update_own" on public.article_run_nodes;
create policy "article_run_nodes_update_own"
on public.article_run_nodes
for update
using (auth.uid() = user_id)
with check (auth.uid() = user_id);

drop policy if exists "article_run_nodes_delete_own" on public.article_run_nodes;
create policy "article_run_nodes_delete_own"
on public.article_run_nodes
for delete
using (auth.uid() = user_id);
