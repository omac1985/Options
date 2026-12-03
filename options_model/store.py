"""Writes to Postgres (Supabase). Connection string comes from DATABASE_URL
in the local .env file; it is never logged."""

from __future__ import annotations

import gzip
import hashlib
import json
import os
from dataclasses import asdict
from pathlib import Path

from .models import OptionQuote, RawResponse, StockBar


def _jsonable(o):
    return o.isoformat() if hasattr(o, "isoformat") else str(o)


class Store:
    def __init__(self, dsn: str | None = None, raw_dir: Path | None = None):
        import psycopg  # imported here so --dry-run works without it
        self.conn = psycopg.connect(dsn or os.environ["DATABASE_URL"], autocommit=False)
        self.raw_dir = raw_dir or Path(os.environ.get("RAW_DIR", "raw_archive"))

    def start_run(self, kind: str, code_version: str) -> int:
        with self.conn.cursor() as cur:
            cur.execute("insert into runs (kind, code_version) values (%s, %s) returning run_id",
                        (kind, code_version))
            run_id = cur.fetchone()[0]
        self.conn.commit()
        return run_id

    def finish_run(self, run_id: int, status: str, notes: str) -> None:
        with self.conn.cursor() as cur:
            cur.execute("update runs set finished_at = now(), status = %s, notes = %s "
                        "where run_id = %s", (status, notes, run_id))
        self.conn.commit()

    def save_raw(self, run_id: int, raw: RawResponse) -> int:
        body = json.dumps(raw.body, sort_keys=True).encode()
        digest = hashlib.sha256(body).hexdigest()
        rel = Path(raw.fetched_at.strftime("%Y-%m-%d")) / f"{raw.source}-{digest[:16]}.json.gz"
        path = self.raw_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_bytes(gzip.compress(body))
        with self.conn.cursor() as cur:
            cur.execute(
                "insert into raw_responses (run_id, source, endpoint, fetched_at, http_status, "
                "sha256, raw_path) values (%s,%s,%s,%s,%s,%s,%s) returning raw_id",
                (run_id, raw.source, raw.endpoint, raw.fetched_at, raw.http_status,
                 digest, rel.as_posix()))
            return cur.fetchone()[0]

    def save_quotes(self, quotes: list[OptionQuote], raw_id: int) -> None:
        rows = [(q.ticker, q.expiry, q.strike, q.option_right, q.as_of, q.bid, q.ask, q.mid,
                 q.iv, q.delta, q.gamma, q.theta, q.vega, q.open_interest, q.volume,
                 q.source, q.fetched_at, raw_id) for q in quotes]
        with self.conn.cursor() as cur:
            cur.executemany(
                "insert into option_quotes (ticker, expiry, strike, option_right, as_of, bid, ask, "
                "mid, iv, delta, gamma, theta, vega, open_interest, volume, source, fetched_at, "
                "raw_id) values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                "on conflict do nothing", rows)

    def save_bars(self, bars: list[StockBar], raw_id: int) -> None:
        rows = [(b.ticker, b.bar_date, b.open, b.high, b.low, b.close, b.volume, b.source,
                 b.feed, b.fetched_at, raw_id) for b in bars]
        with self.conn.cursor() as cur:
            cur.executemany(
                "insert into stock_bars (ticker, bar_date, open, high, low, close, volume, "
                "source, feed, fetched_at, raw_id) values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                "on conflict do nothing", rows)

    def save_rejects(self, run_id: int, raw_id: int, source: str,
                     rejects: list[tuple[object, str]]) -> None:
        with self.conn.cursor() as cur:
            cur.executemany(
                "insert into rejected_rows (run_id, raw_id, source, reason, row_data) "
                "values (%s,%s,%s,%s,%s::jsonb)",
                [(run_id, raw_id, source, reason, json.dumps(asdict(row), default=_jsonable))
                 for row, reason in rejects])

    def save_rates(self, rows: dict, source: str, fetched_at) -> None:
        with self.conn.cursor() as cur:
            cur.executemany(
                "insert into rates (rate_date, source, value_pct, fetched_at) "
                "values (%s,%s,%s,%s) on conflict do nothing",
                [(d, source, v, fetched_at) for d, v in rows.items()])

    def closes_upto(self, ticker: str, day) -> list[tuple]:
        """[(bar_date, close)] oldest first, Alpaca IEX bars on or before day."""
        with self.conn.cursor() as cur:
            cur.execute("select bar_date, close from stock_bars where ticker = %s and "
                        "bar_date <= %s and source = 'alpaca' order by bar_date", (ticker, day))
            return [(d, float(c)) for d, c in cur.fetchall()]

    def iv_history(self, ticker: str, before, quote_source: str, method: str) -> list[float]:
        with self.conn.cursor() as cur:
            cur.execute("select atm_iv_30d from daily_vol where ticker = %s and trade_date < %s "
                        "and quote_source = %s and method_version = %s and atm_iv_30d is not null "
                        "order by trade_date desc limit 300",
                        (ticker, before, quote_source, method))
            return [float(v) for (v,) in reversed(cur.fetchall())]

    def has_daily_vol(self, ticker: str, day, quote_source: str, method: str) -> bool:
        with self.conn.cursor() as cur:
            cur.execute("select 1 from daily_vol where ticker = %s and trade_date = %s and "
                        "quote_source = %s and method_version = %s",
                        (ticker, day, quote_source, method))
            return cur.fetchone() is not None

    def save_daily_vol(self, row: dict) -> None:
        cols = list(row)
        with self.conn.cursor() as cur:
            cur.execute(
                f"insert into daily_vol ({', '.join(cols)}) values "
                f"({', '.join(['%s'] * len(cols))}) on conflict do nothing",
                [json.dumps(v, default=_jsonable) if k == "detail" else v
                 for k, v in row.items()])

    def commit(self) -> None:
        self.conn.commit()
