create table public.ingestion_raw_batches (
 stock_id bigint not null references public.stocks(id),
 source_kind text not null check (source_kind in ('yahoo_daily','sec_facts')),
 period_year integer not null check (period_year between 1900 and 2200),
 payload_sha256 text not null check (payload_sha256 ~ '^[0-9a-f]{64}$'),
 record_count integer not null check (record_count > 0),
 first_date date not null,
 last_date date not null check (last_date >= first_date),
 source_url text not null,
 encoding text not null default 'gzip-base64-json-v1' check (encoding='gzip-base64-json-v1'),
 payload text not null,
 fetched_at timestamptz not null default now(),
 primary key(stock_id,source_kind,period_year,payload_sha256)
);
alter table public.ingestion_raw_batches enable row level security;
revoke all on public.ingestion_raw_batches from public, anon, authenticated, service_role;
grant select, insert on public.ingestion_raw_batches to service_role;
comment on table public.ingestion_raw_batches is 'Immutable content-addressed source batches; raw SEC facts are not normalized financial statements. Existing source tables are preserved.';
