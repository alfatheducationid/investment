create table public.universe_refresh_snapshots (
 snapshot_sha256 text not null check (snapshot_sha256 ~ '^[0-9a-f]{64}$'),
 chunk_no integer not null check (chunk_no>=0),
 chunk_sha256 text not null check (chunk_sha256 ~ '^[0-9a-f]{64}$'),
 record_count integer not null check (record_count>=0),
 records jsonb not null check (jsonb_typeof(records)='array' and jsonb_array_length(records)=record_count),
 summary jsonb,
 observed_at timestamptz not null default now(),
 primary key(snapshot_sha256,chunk_no),
 check ((chunk_no=0 and summary is not null and record_count=0) or (chunk_no>0 and summary is null and record_count>0))
);
alter table public.universe_refresh_snapshots enable row level security;
revoke all on public.universe_refresh_snapshots from public,anon,authenticated,service_role;
grant select,insert on public.universe_refresh_snapshots to service_role;
comment on table public.universe_refresh_snapshots is 'Append-only universe reconciliation snapshots. Manifest chunk 0 inserted after verified chunks. Not a replacement for stocks or a trading signal.';