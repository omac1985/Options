# Step 6 tuning results (3 Dec 2026)

Plan: `tuning_plan.md`, written before any variant ran. Nothing was changed after seeing results.

## Headline: held-out test of the winner (2025-03-01 to 2026-12-02, run once)

Winner by the pre-set rule: **per_ticker_2** (rules-1 on 8 ETFs, up to 2 open trades per ticker
and 3 per sector), saved as `options_model/rules_v2.json`.

| | Rules-2 | Random entry (median of 20) | SPY buy and hold |
|---|---|---|---|
| Trades | 54 | 29.5 | - |
| Win rate | 61.1% | | |
| Expectancy, % of max loss | -0.74 | -5.09 | |
| Total P&L | -$177.50 | | |
| Total return | -0.71% | -2.81% | +26.53% |
| Max drawdown | 6.02% | | |
| Sharpe | -0.05 | | |

The rules beat 80% of the random-entry runs, but still lost a little money and were far behind
holding SPY. First 10 months of the test: -$810 (includes the April 2025 sell-off);
last 11 months: +$633.

By strategy: put credit spreads 24 trades, -$97; call debit 13, +$27; put debit 10, +$89;
call credit 6, -$213; iron condor 1, +$17. Exits: take profit 30, time 18, stop loss 6.

## In-sample table (2023-06-01 to 2025-02-28, 8 ETFs, closed trades only)

IV rank needs 200 days of history, so trading starts around March 2024.

| Variant | Trades | Win % | Exp. % max loss | P&L $ | Return % | Max DD % | Sharpe |
|---|---|---|---|---|---|---|---|
| base | 27 | 66.7 | -2.13 | -320.45 | -1.28 | 3.54 | -0.34 |
| weekly | 36 | 61.1 | -1.74 | -238.95 | -0.96 | 4.92 | -0.19 |
| **per_ticker_2** (winner) | 35 | 68.6 | -0.02 | -25.80 | -0.10 | 4.53 | -0.01 |
| exdiv_credit_only | 49 | 57.1 | -3.11 | -808.25 | -3.23 | 5.74 | -0.39 |
| premium_only | 21 | 76.2 | 2.06 | 107.35 | 0.43 | 1.40 | 0.21 |
| rank_hi_40 | 32 | 62.5 | -5.07 | -687.90 | -2.75 | 4.28 | -0.68 |
| rank_hi_30 | 42 | 69.0 | -1.39 | -245.15 | -0.98 | 4.16 | -0.22 |
| debit_cap | 28 | 64.3 | -5.02 | -714.55 | -2.86 | 5.13 | -0.48 |
| time_exit_14 | 27 | 63.0 | -3.84 | -552.20 | -2.21 | 4.21 | -0.52 |
| short_delta_20 | 16 | 62.5 | -2.61 | -222.10 | -0.89 | 3.13 | -0.26 |
| max_open_8 | 28 | 64.3 | -5.52 | -777.65 | -3.11 | 5.36 | -0.71 |
| more_trades | 120 | 45.8 | -11.62 | -5841.85 | -23.37 | 23.84 | -1.32 |
| more_trades_premium | 47 | 66.0 | -2.19 | -497.55 | -1.99 | 4.56 | -0.50 |
| more_trades_rank40 | 128 | 46.1 | -12.32 | -6497.55 | -25.99 | 26.45 | -1.47 |
| more_trades_premium_rank40 | 60 | 56.7 | -8.76 | -2070.35 | -8.28 | 9.09 | -1.19 |
| more_trades_premium_exit14 | 45 | 64.4 | -1.62 | -434.85 | -1.74 | 5.81 | -0.36 |

premium_only was the only variant in profit, but with 21 trades it missed the 30-trade bar.

## Conclusion

No variant found a meaningful return. The winner was break-even in-sample and slightly negative
on unseen data. Taking more trades made results much worse, not better. Tuning further on this
same history would mostly fit noise, so it stopped here as planned.
