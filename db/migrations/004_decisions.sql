-- Step 4: one row per ticker per trading day per rules version, saying what
-- the engine decided and why, including "no trade". Trades themselves go to
-- the append-only recommendations table (001).
create table if not exists decisions (
    ticker         text not null,
    trade_date     date not null,
    rules_version  text not null,
    run_id         bigint not null references runs(run_id),
    decided_at     timestamptz not null default now(),
    outcome        text not null check (outcome in ('trade', 'no_trade')),
    reason         text,                    -- why not, when no_trade
    rules_fired    jsonb not null,
    rec_id         text references recommendations(rec_id),
    primary key (ticker, trade_date, rules_version)
);

create or replace trigger decisions_append_only
    before update or delete on decisions
    for each row execute function forbid_change();

alter table decisions enable row level security;
grant select, insert on decisions to options_writer;
create policy options_writer_all on decisions for all to options_writer using (true) with check (true);
