-- Step 3: daily volatility measures, one row per ticker per trading day.
create table if not exists rates (
    rate_date     date not null,
    source        text not null,           -- 'fred:DTB3'
    value_pct     numeric(8,4) not null,   -- as published (discount basis)
    fetched_at    timestamptz not null,
    primary key (rate_date, source)
);

create table if not exists daily_vol (
    ticker          text not null,
    trade_date      date not null,
    quote_source    text not null,         -- 'thetadata' end-of-day
    method_version  text not null,         -- e.g. 'vol-1'
    spot            numeric(12,4) not null,
    spot_source     text not null,
    rate            numeric(10,6) not null, -- continuously compounded
    rate_source     text not null,
    atm_iv_30d      numeric(10,6),          -- null if not computable
    rv_20d          numeric(10,6),
    iv_rank         numeric(6,2),           -- null until 200 days of history
    n_expiries      int not null,
    detail          jsonb not null,         -- per-expiry forward, strike, iv, T
    raw_id          bigint references raw_responses(raw_id),
    computed_at     timestamptz not null default now(),
    primary key (ticker, trade_date, quote_source, method_version)
);

alter table rates     enable row level security;
alter table daily_vol enable row level security;

grant select, insert on rates, daily_vol to options_writer;
create policy options_writer_all on rates     for all to options_writer using (true) with check (true);
create policy options_writer_all on daily_vol for all to options_writer using (true) with check (true);
