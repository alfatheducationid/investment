create table public.universe_review_evidence (
 snapshot_sha256 text not null check(snapshot_sha256 ~ '^[0-9a-f]{64}$'),
 evidence_sha256 text not null check(evidence_sha256 ~ '^[0-9a-f]{64}$'),
 record_key text not null,
 review_status text not null,
 evidence jsonb not null,
 observed_at timestamptz not null default now(),
 primary key(snapshot_sha256,record_key,evidence_sha256)
);
alter table public.universe_review_evidence enable row level security;
revoke all on public.universe_review_evidence from public,anon,authenticated,service_role;
grant select,insert on public.universe_review_evidence to service_role;
create table public.raw_storage_manifest (
 stock_id bigint not null references public.stocks(id),
 source_kind text not null check(source_kind in ('yahoo_daily','sec_facts')),
 payload_sha256 text not null check(payload_sha256 ~ '^[0-9a-f]{64}$'),
 object_path text not null unique,
 compressed_bytes bigint not null check(compressed_bytes>0),
 record_count integer not null check(record_count>0),
 first_date date not null,
 last_date date not null check(last_date>=first_date),
 source_url text not null,
 fetched_at timestamptz not null default now(),
 primary key(stock_id,source_kind,payload_sha256)
);
alter table public.raw_storage_manifest enable row level security;
revoke all on public.raw_storage_manifest from public,anon,authenticated,service_role;
grant select,insert on public.raw_storage_manifest to service_role;
create function public.ingestion_capacity_read() returns jsonb language sql stable security invoker set search_path='' as $$
 select jsonb_build_object('db_bytes',pg_database_size(current_database()),'storage_bytes',coalesce(sum(case when metadata->>'size' ~ '^[0-9]+$' then (metadata->>'size')::bigint else 0 end),0),'unknown_sizes',count(*) filter(where metadata->>'size' is null or metadata->>'size' !~ '^[0-9]+$')) from storage.objects
$$;
revoke all on function public.ingestion_capacity_read() from public,anon,authenticated;
grant execute on function public.ingestion_capacity_read() to service_role;