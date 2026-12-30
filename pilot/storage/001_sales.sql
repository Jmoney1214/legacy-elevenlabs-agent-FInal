-- Dedicated sales staging database only. No login creation, public views or provider grants.
begin;
create schema if not exists riley_sales;
revoke all on schema riley_sales from public;

-- Match fulfillment.tenant_for for validated 16-character pilot lead IDs.
create or replace function riley_sales.tenant_for(lead text)
returns text language sql immutable strict security invoker set search_path = pg_catalog
as $$
  select 'qa-' || translate(left(encode(sha256(convert_to(
    '["qa-tenant-v1","' || lead || '"]', 'UTF8')), 'hex'),24),
    '0123456789abcdef','abcdefghijklmnop')
$$;
revoke execute on function riley_sales.tenant_for(text) from public;

-- Immutable completed-task summaries. The private working copy owns mutable state.
create table if not exists riley_sales.tasks (
  tenant_id text not null,
  lead_id text not null check (lead_id ~ '^[a-f0-9]{16}$'),
  task_id text not null,
  parent_id text not null check (parent_id ~ '^[a-f0-9]{16}/[a-f0-9]{16}$'),
  role text not null check (role in ('research','verification','qualification',
                                     'personalization','outreach','auditor')),
  dependencies text[] not null,
  status text not null check (status = 'completed'),
  retry_count smallint not null check (retry_count between 0 and 2),
  budget_cents bigint not null check (budget_cents = 0),
  evidence_ref text not null check (evidence_ref ~ '^[a-f0-9]{64}$'),
  result_ref text not null check (result_ref ~ '^[a-f0-9]{64}$'),
  created_at timestamptz not null default now(),
  primary key (tenant_id,task_id),
  check (tenant_id = riley_sales.tenant_for(lead_id)),
  check (right(parent_id,16) = lead_id and task_id = parent_id || '/' || role),
  check (dependencies = case role
    when 'qualification' then array['research','verification']
    when 'personalization' then array['qualification']
    when 'outreach' then array['personalization']
    when 'auditor' then array['outreach']
    else array[]::text[] end)
);

-- One append-only ledger for decisions, QA, opt-outs and accounting. References only.
create table if not exists riley_sales.events (
  tenant_id text not null,
  lead_id text not null check (lead_id ~ '^[a-f0-9]{16}$'),
  event_id text not null check (event_id ~ '^[a-f0-9]{64}$'),
  kind text not null check (kind in ('evidence','decision','suppression','cost','reply',
    'crm','demo','qa','payment_fixture','account','failure')),
  evidence_ref text not null check (evidence_ref ~ '^[a-f0-9]{64}$'),
  result_ref text not null check (result_ref ~ '^[a-f0-9]{64}$'),
  cost_cents bigint not null check (cost_cents between 0 and 9007199254740991 and (kind = 'cost' or cost_cents = 0)),
  created_at timestamptz not null default now(),
  primary key (tenant_id,event_id),
  check (tenant_id = riley_sales.tenant_for(lead_id))
);
create index if not exists sales_history on riley_sales.events(tenant_id,kind,created_at);
revoke all on riley_sales.tasks, riley_sales.events from public;

-- A tenant role is a dedicated database principal, never a client-supplied session variable.
alter table riley_sales.tasks enable row level security;
alter table riley_sales.tasks force row level security;
drop policy if exists own_tasks on riley_sales.tasks;
create policy own_tasks on riley_sales.tasks
  using (tenant_id = current_user::text) with check (tenant_id = current_user::text);
alter table riley_sales.events enable row level security;
alter table riley_sales.events force row level security;
drop policy if exists own_events on riley_sales.events;
create policy own_events on riley_sales.events
  using (tenant_id = current_user::text) with check (tenant_id = current_user::text);
commit;
