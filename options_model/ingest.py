"""Daily download: python -m options_model.ingest [--dry-run] [--theta] [--tickers SPY QQQ IWM]

Fetches stock bars and option chains, checks every row, and stores raw
responses, accepted rows and rejected rows with their reasons. Read-only
toward the market: it places no orders.
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import subprocess
from collections import Counter
from pathlib import Path

from .checks import check_bar, check_option
from .sources import alpaca, thetadata
from .timeutil import NY, now_utc

DEFAULT_TICKERS = ["SPY", "QQQ", "IWM", "DIA", "XLF", "GLD", "TLT", "XLE"]   # = rules_v2 universe
EXPIRY_WINDOW_DAYS = (20, 60)   # wider than the rules' 30-45 so exits can be tracked
STRIKE_BAND = 0.20              # keep strikes within 20% of the stock price


def load_env(path: Path) -> None:
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def code_version() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"],
                                       text=True, stderr=subprocess.DEVNULL).strip()
    except Exception:
        return "unknown"


def previous_weekday(d: dt.date) -> dt.date:
    d -= dt.timedelta(days=1)
    while d.weekday() >= 5:
        d -= dt.timedelta(days=1)
    return d


def split(rows, check):
    good, bad = [], []
    for r in rows:
        reason = check(r)
        (bad.append((r, reason)) if reason else good.append(r))
    return good, bad


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tickers", nargs="+", default=DEFAULT_TICKERS)
    ap.add_argument("--dry-run", action="store_true", help="fetch and check, store nothing")
    ap.add_argument("--theta", action="store_true", help="also pull ThetaData end-of-day")
    args = ap.parse_args(argv)

    load_env(Path.cwd() / ".env")
    now = now_utc()
    today_ny = now.astimezone(NY).date()
    store = None if args.dry_run else __import__(
        "options_model.store", fromlist=["Store"]).Store()
    run_id = store.start_run("daily", code_version()) if store else 0
    summary = []
    failures = 0

    def handle(raw, rows, check, saver, label):
        nonlocal failures
        if raw.http_status != 200:
            failures += 1
            summary.append(f"FAIL  {label}: HTTP {raw.http_status}")
            if store:
                store.save_raw(run_id, raw)
            return
        good, bad = split(rows, check)
        if store:
            raw_id = store.save_raw(run_id, raw)
            saver(good, raw_id)
            store.save_rejects(run_id, raw_id, raw.source, bad)
            store.commit()
        reasons = Counter(r for _, r in bad).most_common(3)
        summary.append(f"OK    {label}: {len(good)} kept, {len(bad)} rejected"
                       + (f" (top reasons: {reasons})" if bad else ""))

    for t in args.tickers:
        raw = alpaca.fetch_bars(t, today_ny - dt.timedelta(days=400))
        bars = alpaca.parse_bars(raw, t) if raw.http_status == 200 else []
        handle(raw, bars, lambda b: check_bar(b, today_ny),
               store.save_bars if store else None, f"{t} stock bars (alpaca)")
        good_bars = [b for b in bars if check_bar(b, today_ny) is None]
        if not good_bars:
            failures += 1
            summary.append(f"FAIL  {t}: no valid stock price, skipping its options")
            continue
        spot = max(good_bars, key=lambda b: b.bar_date).close

        def near(quotes):
            return [q for q in quotes if abs(q.strike / spot - 1) <= STRIKE_BAND]

        lo, hi = (today_ny + dt.timedelta(days=d) for d in EXPIRY_WINDOW_DAYS)
        for raw in alpaca.fetch_chain(t, lo, hi):
            quotes = near(alpaca.parse_chain(raw, t)) if raw.http_status == 200 else []
            handle(raw, quotes, lambda q: check_option(q, now),
                   store.save_quotes if store else None, f"{t} option chain (alpaca)")

        if args.theta:
            day = previous_weekday(today_ny)
            raw = thetadata.fetch_eod(t, day)
            quotes = thetadata.parse_eod(raw, t, day) if raw.http_status == 200 else []
            quotes = near([q for q in quotes if lo <= q.expiry <= hi])
            handle(raw, quotes, lambda q: check_option(q, now),
                   store.save_quotes if store else None, f"{t} end-of-day {day} (thetadata)")

    status = "ok" if failures == 0 else "partial"
    if store:
        store.finish_run(run_id, status, "\n".join(summary))
    print("\n".join(summary))
    print(f"Run {'(dry run)' if args.dry_run else run_id}: {status}")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
