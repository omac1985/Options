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
