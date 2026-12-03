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
