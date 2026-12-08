create table public.universe_eligibility_runs (
 run_sha256 text primary key check(run_sha256 ~ '^[0-9a-f]{64}$'),
 snapshot_sha256 text not null check(snapshot_sha256 ~ '^[0-9a-f]{64}$'),
 rule_version text not null,
 record_count integer not null check(record_count>0),
 summary jsonb not null,
 completed_at timestamptz not null default now()
);
create table public.universe_eligibility (
 run_sha256 text not null check(run_sha256 ~ '^[0-9a-f]{64}$'),
 record_key text not null,
 ticker text not null,
 exchange text,
 existing_stock_id bigint references public.stocks(id),
 status text not null check(status in ('ELIGIBLE','EXCLUDED','UNRESOLVED','INACTIVE')),
 classification text not null,
 reason text not null,
 evidence_sha256 text,
 registration_required boolean not null default false,
 primary key(run_sha256,record_key)
);
create index universe_eligibility_status_idx on public.universe_eligibility(run_sha256,status);
alter table public.universe_eligibility enable row level security;
alter table public.universe_eligibility_runs enable row level security;
revoke all on public.universe_eligibility,public.universe_eligibility_runs from public,anon,authenticated,service_role;
grant select,insert on public.universe_eligibility,public.universe_eligibility_runs to service_role;
comment on table public.universe_eligibility_runs is 'Only completed and verified classification runs; consume eligibility rows using a completed run ID.';
