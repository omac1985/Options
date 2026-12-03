-- Step 5: one row per backtest run, with its settings, summary, trades and
-- daily equity, so the web page can show them.
create table if not exists backtests (
    backtest_id    bigint generated always as identity primary key,
    created_at     timestamptz not null default now(),
    rules_version  text not null,
    params         jsonb not null,
    summary        jsonb not null,
    trades         jsonb not null,
    equity         jsonb not null
);

alter table backtests enable row level security;
grant select, insert on backtests to options_writer;
create policy options_writer_all on backtests for all to options_writer using (true) with check (true);
