# Options model

A rules-based options **paper-trading** research model. It never places real orders.

- Design: deterministic rules fed only by verified data, every number traced to its source.
- Data: free tiers only (Alpaca paper account, ThetaData free) until a clear need for paid data shows up.
- Output: an append-only log of recommendations, graded later against real prices, shown in a simple daily web app.

## Daily data download (step 2)

```
pip install -r requirements.txt
python -m options_model.ingest --dry-run          # fetch and check only, stores nothing
python -m options_model.ingest --theta            # store; needs DATABASE_URL in .env and the Theta Terminal running
```

`.env` (never committed) holds `ALPACA_KEY_ID`, `ALPACA_SECRET_KEY` and `DATABASE_URL`.
The database tables are in `db/migrations/001_init.sql`. Raw responses are kept gzipped in
`raw_archive/` (git-ignored), and each database row points to the file it came from by hash.
Rows that fail a check go to `rejected_rows` with the reason, never into the price tables.

## Volatility (step 3)

```
python -m options_model.volrun backfill --start 2023-06-01   # history, oldest day first (slow: 1 ThetaData request at a time)
python -m options_model.volrun daily                         # previous weekday
python -m options_model.volrun compare                       # our IV vs Alpaca's on the latest stored chain
```

Per ticker and day it stores 30-day at-the-money implied volatility (Black-76 on the forward
from put-call parity, total variance interpolated between the expiries either side of 30 days),
20-day realised volatility from IEX closes, and IV rank over the past 252 trading days
(empty until 200 days exist). The interest rate is FRED's 3-month T-bill (DTB3).

## Rules engine (step 4)

```
python -m options_model.engine dry                                    # latest stored day, print only
python -m options_model.engine dry --start 2023-06-01 --json          # replay history, print only
python -m options_model.engine run                                    # log the latest day (before the next open)
```

The rules and every threshold are in `options_model/rules_v1.json`; the steps are in
`options_model/rules.py` (data gate, trend and volatility signals, strategy table, monthly
expiry 30-45 days out, ex-dividend filter, strikes by our own delta, liquidity, credit/debit
limits, sizing on a $25,000 paper account, portfolio limits, fixed ranking). Any failed step
means "no trade" with the reason.

`run` writes each trade as one JSON record to the append-only `recommendations` table and
to `output/recs/<date>.json`, and one row per ticker to `decisions` (trade or no trade, with
the rules that fired). Records with any missing field are rejected. Nothing places orders.

Known gaps on the free data: no open interest (the bid-ask check stands in for liquidity on
these three ETFs), and ex-dividend dates use a fixed quarterly window (10th-28th of Mar, Jun,
Sep, Dec) instead of announced dates.

## Grading and backtest (step 5)

```
python -m options_model.backtest --start 2023-06-01 --seeds 20   # replay the rules and grade every trade
python -m options_model.engine grade                              # score logged paper trades that have closed
```

`options_model/grader.py` checks each open trade once a day at the close: take profit, stop loss,
time exit at 21 days to expiry, or settlement at intrinsic value after expiry. Exits use the same
fill assumption as entries (mid worsened by 25% of the bid-ask) plus $0.65 per contract per leg each
way. Days with a leg unquoted are skipped, never guessed. The backtest uses exactly this grader.

The backtest walks the days in order using only data that existed at each close, keeps the
portfolio limits, and reports win rate, expectancy as a share of max loss, return, max drawdown and
Sharpe, overall, per strategy and for each half of the period. Benchmarks: SPY bought and held, and
the same strategy mix entered on random days (`--seeds` runs). Results go to
`output/backtest/<time>.json` and the `backtests` table.

## Daily page and evening run (step 6)

```
streamlit run app/app.py           # the daily page, read-only, at http://localhost:8501
python -m options_model.daily      # the whole evening run: ingest, volrun, engine run, engine grade
```

Forward paper trading uses the frozen rules in `options_model/rules_v2.json` (8 ETFs, up to 2
open trades per ticker). `scripts/daily.ps1` is the Windows Task Scheduler entry: it starts the
Theta Terminal if needed and runs the evening run each weekday at about 18:15 New York time.
Logs go to `output/daily/<date>.log`.
