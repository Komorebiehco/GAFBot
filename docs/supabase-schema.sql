create table if not exists public.gafbot_users (
  telegram_id bigint primary key,
  full_name text not null default '',
  username text,
  status text not null default 'free' check (status in ('free', 'vip')),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists public.gafbot_orders (
  order_id text primary key,
  user_id bigint not null,
  chat_id bigint not null,
  created_time double precision not null,
  status text not null default 'pending',
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists public.gafbot_accounts (
  id text primary key,
  display_phone text not null,
  status text not null default 'unknown' check (status in ('unknown', 'alive', 'frozen', 'dead', 'warning')),
  status_message text,
  proxy_label text not null default 'Pool / automatic',
  config_ciphertext text not null,
  session_object text not null unique,
  api_token_hash text not null,
  api_token_ciphertext text,
  api_expires_at timestamptz not null,
  created_by bigint,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  last_checked_at timestamptz
);

-- Panel notes are stored inside config_ciphertext through SupabaseStore.
-- This keeps notes encrypted and avoids exposing another plaintext account field.

alter table public.gafbot_accounts
  add column if not exists api_token_ciphertext text;

create table if not exists public.gafbot_account_operations (
  account_id text not null references public.gafbot_accounts(id) on delete cascade,
  operation text not null check (operation in ('two_fa', 'kick_devices', 'prevent_recovery', 'convert_api', 'okpay_balance')),
  status text not null default 'pending' check (status in ('pending', 'success', 'failed')),
  message text,
  detail jsonb not null default '{}'::jsonb,
  started_at timestamptz not null default now(),
  completed_at timestamptz,
  updated_at timestamptz not null default now(),
  primary key (account_id, operation)
);

alter table public.gafbot_account_operations
  drop constraint if exists gafbot_account_operations_operation_check;
alter table public.gafbot_account_operations
  add constraint gafbot_account_operations_operation_check
  check (operation in ('two_fa', 'kick_devices', 'prevent_recovery', 'convert_api', 'okpay_balance'));

insert into public.gafbot_account_operations (
  account_id, operation, status, message, started_at, completed_at, updated_at
)
select id, 'convert_api', 'success', '账号已转换并导入', created_at, created_at, created_at
from public.gafbot_accounts
on conflict (account_id, operation) do nothing;

create table if not exists public.gafbot_audit_logs (
  id bigint generated always as identity primary key,
  actor_telegram_id bigint,
  action text not null,
  target text,
  detail jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

create table if not exists public.gafbot_login_challenges (
  telegram_id bigint primary key,
  code_hash text not null,
  attempts integer not null default 0 check (attempts between 0 and 5),
  expires_at timestamptz not null,
  created_at timestamptz not null default now()
);

create table if not exists public.gafbot_operation_stats (
  operation text primary key check (operation in ('two_fa', 'kick_devices', 'prevent_recovery', 'convert_api', 'okpay_balance')),
  success_count bigint not null default 0 check (success_count >= 0),
  failed_count bigint not null default 0 check (failed_count >= 0),
  pending_count bigint not null default 0 check (pending_count >= 0),
  updated_at timestamptz not null default now()
);

alter table public.gafbot_operation_stats
  drop constraint if exists gafbot_operation_stats_operation_check;
alter table public.gafbot_operation_stats
  add constraint gafbot_operation_stats_operation_check
  check (operation in ('two_fa', 'kick_devices', 'prevent_recovery', 'convert_api', 'okpay_balance'));

insert into public.gafbot_operation_stats (operation)
values ('two_fa'), ('kick_devices'), ('prevent_recovery'), ('convert_api'), ('okpay_balance')
on conflict (operation) do nothing;

create or replace function public.gafbot_operation_start(operation_name text, item_count integer)
returns void
language plpgsql
security definer
set search_path = public
as $$
begin
  if operation_name not in ('two_fa', 'kick_devices', 'prevent_recovery', 'convert_api', 'okpay_balance') then
    raise exception 'invalid operation';
  end if;
  insert into public.gafbot_operation_stats (operation, pending_count)
  values (operation_name, greatest(item_count, 0))
  on conflict (operation) do update
  set pending_count = gafbot_operation_stats.pending_count + greatest(item_count, 0),
      updated_at = now();
end;
$$;

create or replace function public.gafbot_operation_complete(operation_name text, succeeded boolean)
returns void
language plpgsql
security definer
set search_path = public
as $$
begin
  update public.gafbot_operation_stats
  set success_count = success_count + case when succeeded then 1 else 0 end,
      failed_count = failed_count + case when succeeded then 0 else 1 end,
      pending_count = greatest(pending_count - 1, 0),
      updated_at = now()
  where operation = operation_name;
end;
$$;

create index if not exists gafbot_accounts_created_at_idx on public.gafbot_accounts (created_at desc);
create index if not exists gafbot_account_operations_updated_at_idx
  on public.gafbot_account_operations (updated_at desc);
create index if not exists gafbot_audit_created_at_idx on public.gafbot_audit_logs (created_at desc);
create index if not exists gafbot_orders_created_time_idx on public.gafbot_orders (created_time);

alter table public.gafbot_users enable row level security;
alter table public.gafbot_orders enable row level security;
alter table public.gafbot_accounts enable row level security;
alter table public.gafbot_account_operations enable row level security;
alter table public.gafbot_audit_logs enable row level security;
alter table public.gafbot_login_challenges enable row level security;
alter table public.gafbot_operation_stats enable row level security;

revoke all on table public.gafbot_users from anon, authenticated;
revoke all on table public.gafbot_orders from anon, authenticated;
revoke all on table public.gafbot_accounts from anon, authenticated;
revoke all on table public.gafbot_account_operations from anon, authenticated;
revoke all on table public.gafbot_audit_logs from anon, authenticated;
revoke all on table public.gafbot_login_challenges from anon, authenticated;
revoke all on table public.gafbot_operation_stats from anon, authenticated;
revoke all on function public.gafbot_operation_start(text, integer) from public, anon, authenticated;
revoke all on function public.gafbot_operation_complete(text, boolean) from public, anon, authenticated;
grant execute on function public.gafbot_operation_start(text, integer) to service_role;
grant execute on function public.gafbot_operation_complete(text, boolean) to service_role;

insert into storage.buckets (id, name, public, file_size_limit)
values ('gafbot-private', 'gafbot-private', false, 52428800)
on conflict (id) do update set public = false, file_size_limit = excluded.file_size_limit;
