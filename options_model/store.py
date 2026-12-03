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

    # ---- step 4: rules engine

    def daily_vol_row(self, ticker: str, day, quote_source: str, method: str) -> dict | None:
        with self.conn.cursor() as cur:
            cur.execute("select d.spot, d.spot_source, d.rate, d.atm_iv_30d, d.rv_20d, d.iv_rank, "
                        "d.raw_id, d.computed_at, r.raw_path, r.source from daily_vol d "
                        "left join raw_responses r on r.raw_id = d.raw_id where d.ticker = %s and "
                        "d.trade_date = %s and d.quote_source = %s and d.method_version = %s",
                        (ticker, day, quote_source, method))
            row = cur.fetchone()
        if row is None:
            return None
        keys = ["spot", "spot_source", "rate", "iv30", "rv20", "iv_rank", "raw_id",
                "computed_at", "raw_path", "raw_source"]
        out = dict(zip(keys, row))
        for k in ("spot", "rate", "iv30", "rv20", "iv_rank"):
            out[k] = None if out[k] is None else float(out[k])
        return out

    def read_raw(self, raw_path: str):
        return json.loads(gzip.decompress((self.raw_dir / raw_path).read_bytes()))

    def open_trades(self, day) -> list[dict]:
        """Recommendations with no graded outcome whose time exit is after day."""
        with self.conn.cursor() as cur:
            cur.execute("select r.rec_id, r.record->'underlying'->>'ticker' from recommendations r "
                        "left join outcomes o on o.rec_id = r.rec_id where o.rec_id is null and "
                        "(r.record->'exit_plan'->>'time_exit_date')::date > %s and "
                        "(r.record->'underlying'->>'price_as_of')::date < %s", (day, day))
            return [{"rec_id": a, "ticker": b} for a, b in cur.fetchall()]

    def save_recommendation(self, rec: dict, run_id: int) -> None:
        i = rec["identity"]
        with self.conn.cursor() as cur:
            cur.execute("insert into recommendations (rec_id, created_at, rules_version, run_id, "
                        "record) values (%s, %s, %s, %s, %s::jsonb) on conflict do nothing",
                        (i["rec_id"], i["created_at"], i["rules_version"], run_id,
                         json.dumps(rec, default=_jsonable)))

    def has_decision(self, ticker: str, day, rules_version: str) -> bool:
        with self.conn.cursor() as cur:
            cur.execute("select 1 from decisions where ticker = %s and trade_date = %s and "
                        "rules_version = %s", (ticker, day, rules_version))
            return cur.fetchone() is not None

    def save_decision(self, ticker, day, rules_version, run_id, outcome, reason, fired,
                      rec_id) -> None:
        with self.conn.cursor() as cur:
            cur.execute("insert into decisions (ticker, trade_date, rules_version, run_id, outcome, "
                        "reason, rules_fired, rec_id) values (%s,%s,%s,%s,%s,%s,%s::jsonb,%s) "
                        "on conflict do nothing",
                        (ticker, day, rules_version, run_id, outcome, reason,
                         json.dumps(fired), rec_id))

    # ---- step 5: grading and backtests

    def save_backtest(self, version, params, summary, trades, equity) -> None:
        with self.conn.cursor() as cur:
            cur.execute("insert into backtests (rules_version, params, summary, trades, equity) "
                        "values (%s, %s::jsonb, %s::jsonb, %s::jsonb, %s::jsonb)",
                        (version, *(json.dumps(x, default=_jsonable)
                                    for x in (params, summary, trades, equity))))

    def ungraded(self) -> list[dict]:
        with self.conn.cursor() as cur:
            cur.execute("select r.record from recommendations r left join outcomes o "
                        "on o.rec_id = r.rec_id where o.rec_id is null order by r.created_at")
            return [row[0] for row in cur.fetchall()]

    def save_outcome(self, rec_id: str, outcome: dict) -> None:
        with self.conn.cursor() as cur:
            cur.execute("insert into outcomes (rec_id, graded_at, exit_date, exit_reason, "
                        "exit_price, pnl_usd, detail) values (%s, now(), %s, %s, %s, %s, %s::jsonb) "
                        "on conflict do nothing",
                        (rec_id, outcome["exit_date"], outcome["exit_reason"],
                         outcome["exit_price"], outcome["pnl_usd"],
                         json.dumps(outcome, default=_jsonable)))


class RetryingStore:
    """A Store whose read-only lookups reconnect and retry when the
    connection drops (home Wi-Fi to the Supabase pooler drops now and then).
    Writes go straight through with no retry, so nothing is written twice
    or silently lost."""

    READS = {"daily_vol_row", "read_raw", "closes_upto", "iv_history", "has_daily_vol"}

    def __init__(self, factory=None, retries: int = 6, wait_s: float = 5.0):
        self._factory = factory or Store
        self._retries, self._wait = retries, wait_s
        self._store = self._factory()

    def _reconnect(self):
        import psycopg
        try:
            self._store.conn.close()
        except Exception:
            pass
        try:
            self._store = self._factory()
        except psycopg.OperationalError:
            pass        # still down: the next attempt fails and waits again

    def __getattr__(self, name):
        attr = getattr(self._store, name)
        if name not in self.READS or not callable(attr):
            return attr

        def call(*a, **kw):
            import time
            import psycopg
            for attempt in range(self._retries):
                try:
                    return getattr(self._store, name)(*a, **kw)
                except psycopg.OperationalError:
                    if attempt == self._retries - 1:
                        raise
                    time.sleep(self._wait * (attempt + 1))
                    self._reconnect()
        return call
