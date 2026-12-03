-- Step 2: data store for the options model.
-- Every market value keeps its source, the time it was fetched, and a link
-- to the raw response it came from, so any number can be traced.

create table if not exists runs (
    run_id        bigserial primary key,
    started_at    timestamptz not null default now(),
    finished_at   timestamptz,
    kind          text not null check (kind in ('daily', 'backfill', 'manual')),
    status        text not null default 'running'
                  check (status in ('running', 'ok', 'failed', 'partial')),
    code_version  text not null,          -- git commit of the code that ran
    notes         text
);

create table if not exists raw_responses (
    raw_id        bigserial primary key,
    run_id        bigint not null references runs(run_id),
    source        text not null,           -- 'alpaca' | 'thetadata'
    endpoint      text not null,           -- path and query, never keys
    fetched_at    timestamptz not null,
    http_status   int not null,
    sha256        text not null,           -- hash of the body, for integrity
    raw_path      text not null            -- gzipped body in the raw archive
    -- Bodies are kept as files, not in the database: a full chain is ~3 MB
    -- and the free database tier is small.
);

create table if not exists stock_bars (
    ticker        text not null,
    bar_date      date not null,
    open          numeric(12,4) not null,
    high          numeric(12,4) not null,
    low           numeric(12,4) not null,
    close         numeric(12,4) not null,
    volume        bigint not null,
    source        text not null,
    feed          text not null,           -- e.g. 'iex'
    fetched_at    timestamptz not null,
    raw_id        bigint not null references raw_responses(raw_id),
    primary key (ticker, bar_date, source)
);

create table if not exists option_quotes (
    ticker        text not null,           -- underlying, e.g. 'SPY'
    expiry        date not null,
    strike        numeric(12,3) not null,
    option_right  text not null check (option_right in ('call', 'put')),
    as_of         timestamptz not null,    -- market time the quote describes
    bid           numeric(12,4),
    ask           numeric(12,4),
    mid           numeric(12,4),           -- (bid + ask) / 2 when both > 0
    iv            numeric(10,6),           -- vendor IV, null if not supplied
    delta         numeric(10,6),
    gamma         numeric(12,8),
    theta         numeric(12,6),
    vega          numeric(12,6),
    open_interest bigint,
    volume        bigint,
    source        text not null,
    fetched_at    timestamptz not null,
    raw_id        bigint not null references raw_responses(raw_id),
    primary key (ticker, expiry, strike, option_right, as_of, source)
);
create index if not exists option_quotes_lookup
    on option_quotes (ticker, as_of, expiry);

create table if not exists rejected_rows (
    id            bigserial primary key,
    run_id        bigint not null references runs(run_id),
    raw_id        bigint references raw_responses(raw_id),
    source        text not null,
    reason        text not null,
    row_data      jsonb not null
);

-- Filled from step 4 onward; created now so the shape is fixed early.
create table if not exists recommendations (
    rec_id        text primary key,
    created_at    timestamptz not null,
    rules_version text not null,
    run_id        bigint not null references runs(run_id),
    record        jsonb not null           -- the full logged record
);

create table if not exists outcomes (
    rec_id        text primary key references recommendations(rec_id),
    graded_at     timestamptz not null,
    exit_date     date not null,
    exit_reason   text not null,
    exit_price    numeric(12,4) not null,
    pnl_usd       numeric(12,2) not null,
    detail        jsonb not null
);

-- Append-only: recommendations may never be edited or deleted.
create or replace function forbid_change() returns trigger
language plpgsql set search_path = '' as $$
begin
    raise exception 'recommendations are append-only';
end $$;

drop trigger if exists recommendations_append_only on recommendations;
create trigger recommendations_append_only
    before update or delete on recommendations
    for each row execute function forbid_change();

-- Supabase exposes the public schema over its web API. Row level security
-- with no policies blocks that API entirely; the model connects directly
-- as the database owner, which is not affected.
alter table runs            enable row level security;
alter table raw_responses   enable row level security;
alter table stock_bars      enable row level security;
alter table option_quotes   enable row level security;
alter table rejected_rows   enable row level security;
alter table recommendations enable row level security;
alter table outcomes        enable row level security;
