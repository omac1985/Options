# Step 6 tuning plan (written 3 Dec 2026, before any variant was run)

Goal: find rule changes that give a meaningful return on free data, without fooling ourselves.
Every variant below is fixed in advance. Nothing is added or changed after seeing results.

## Protocol

1. **In-sample (tuning) period:** 2023-06-01 to 2025-02-28. Every variant runs as its own
   portfolio (`backtest.Book` with its own config) in one pass over the days
   (`python -m options_model.tune`). Only trades that closed inside the period count.
   IV rank needs 200 days of history, so trading in practice starts around March 2024.
2. **Pick the winner:** the highest `expectancy_pct_of_max_loss` among variants with at least
   30 closed trades in-sample. A tie goes to the variant with more trades. If no variant
   reaches 30 trades, the bar drops to 20 and the report says so.
3. **Held-out test, run once:** the winner on 2025-03-01 to 2026-12-02 with 20 random-entry seeds,
   through the normal backtest (`--config options_model/rules_v2.json`). That result is the
   headline. No changes after seeing it. (This period includes the April 2025 sell-off.)
4. Report the full in-sample table, so it's clear how many variants were tried.

## Universe (all variants)

The 3 original ETFs plus 5 more, backfilled from 2023-06-01: SPY, QQQ, IWM, DIA, XLF, GLD, TLT, XLE.

| Ticker | Credit width | Sector (portfolio limit) | Ex-dividend handling for short calls |
|---|---|---|---|
| SPY | $5 | us-large | quarterly window (10th-28th of Mar/Jun/Sep/Dec) |
| DIA | $5 | us-large (same index family as SPY) | monthly payer: short calls always blocked |
| QQQ | $5 | us-tech | quarterly window |
| IWM | $5 | us-small | quarterly window |
| XLF | $1 | us-financials | quarterly window |
| XLE | $2 | us-energy | quarterly window |
| GLD | $5 | gold | none (pays no dividend) |
| TLT | $2 | treasuries | monthly payer: short calls always blocked |

DIA pays monthly, so it is treated like TLT, not as a quarterly payer.

## Variants

All start from rules-1 (rules_v1.json) on the 8-ETF universe; each changes only what is listed.

| # | Name | Change from rules-1 |
|---|---|---|
| 1 | base | none (rules-1 on 8 ETFs) |
| 2 | weekly | weekly expiries allowed (`expiry.monthly_only` false) |
| 3 | per_ticker_2 | up to 2 open trades per ticker, 3 per sector |
| 4 | exdiv_credit_only | ex-dividend block only for credit trades with a short call (call credit spread, iron condor); call debit spreads allowed |
| 5 | premium_only | no debit spreads (sell premium only) |
| 6 | rank_hi_40 | sell premium from IV rank 40 (was 50) |
| 7 | rank_hi_30 | sell premium from IV rank 30 |
| 8 | debit_cap | debit spread width capped so one contract fits the $500 risk limit: SPY/QQQ/DIA/GLD $10, IWM $8, TLT/XLE $4, XLF $2 |
| 9 | time_exit_14 | time exit at 14 days to expiry (was 21) |
| 10 | short_delta_20 | credit spreads sell the 0.20-delta strike (was 0.25) |
| 11 | max_open_8 | up to 8 open trades in total (was 5) |
| 12 | more_trades | 2 + 3 + 4 + 8 + 11 together |
| 13 | more_trades_premium | 12 + premium_only |
| 14 | more_trades_rank40 | 12 + rank_hi_40 |
| 15 | more_trades_premium_rank40 | 13 + rank_hi_40 |
| 16 | more_trades_premium_exit14 | 13 + time_exit_14 |

## Not changed

Fill assumption (25% of the bid-ask against us), commission ($0.65 per contract per leg),
the $25,000 account and 2% max loss per trade. Raising the risk per trade would make returns
look bigger without making the rules any better, so it is deliberately left alone.
