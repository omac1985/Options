"""Volatility runs.

  python -m options_model.volrun backfill --start 2023-06-01 [--end 2026-12-02]
  python -m options_model.volrun daily            # today after 17:45 ET, else previous weekday
  python -m options_model.volrun compare          # our IV vs Alpaca's, latest stored chain

Uses ThetaData end-of-day quotes for the daily measures (one consistent
source for history and today), Alpaca IEX closes for the stock price and
realised volatility, and FRED's 3-month T-bill for the interest rate.
Days are processed oldest first, so IV rank only ever looks backwards.
"""

from __future__ import annotations

import argparse
import datetime as dt
import statistics
import sys
from pathlib import Path

from . import pricing, vol
from .checks import check_option
from .ingest import DEFAULT_TICKERS, code_version, load_env, previous_weekday
from .sources import alpaca, rates, thetadata
from .timeutil import NY

QUOTE_SOURCE = "thetadata"
MAX_DTE = 100


def weekdays(start: dt.date, end: dt.date):
    d = start
    while d <= end:
        if d.weekday() < 5:
            yield d
        d += dt.timedelta(days=1)


def compute_day(store, ticker: str, day: dt.date, rate_table: dict, run_id: int,
                closes: list[tuple]) -> str:
    if store.has_daily_vol(ticker, day, QUOTE_SOURCE, vol.METHOD_VERSION):
        return "skip (already stored)"
    upto = [c for d, c in closes if d <= day]
    if not upto or max(d for d, _ in closes if d <= day) != day:
        return "skip (no stock close that day: holiday or missing)"
    spot = upto[-1]
    r = rates.rate_on(rate_table, day)
    if r is None:
        return "FAIL no interest rate within 7 days"

    raw = thetadata.fetch_eod(ticker, day, max_dte=MAX_DTE)
    if raw.http_status != 200:
        store.save_raw(run_id, raw)
        store.commit()
        return f"FAIL ThetaData HTTP {raw.http_status}"
    raw_id = store.save_raw(run_id, raw)
    check_time = dt.datetime.combine(day, dt.time(18, 0), tzinfo=NY)
    quotes = [q for q in thetadata.parse_eod(raw, ticker, day)
              if abs(q.strike / spot - 1) <= 0.20 and check_option(q, check_time) is None]
    as_of = dt.datetime.combine(day, dt.time(16, 0), tzinfo=NY)
    points = vol.atm_iv_by_expiry(quotes, spot, r, as_of)
    iv30 = vol.constant_maturity_iv(points)
    rv = vol.realised_vol(upto)
    rank = None
    if iv30 is not None:
        rank = vol.iv_rank(store.iv_history(ticker, day, QUOTE_SOURCE, vol.METHOD_VERSION), iv30)
    store.save_daily_vol({
        "ticker": ticker, "trade_date": day, "quote_source": QUOTE_SOURCE,
        "method_version": vol.METHOD_VERSION, "spot": spot, "spot_source": "alpaca:iex",
        "rate": r, "rate_source": rates.SOURCE, "atm_iv_30d": iv30, "rv_20d": rv,
        "iv_rank": rank, "n_expiries": len(points),
        "detail": {str(k): v for k, v in sorted(points.items())}, "raw_id": raw_id})
    store.commit()
    fmt = lambda v: "n/a" if v is None else f"{v:.4f}"
    return (f"ok  iv30={fmt(iv30)}  rv20={fmt(rv)}  "
            f"rank={'n/a' if rank is None else f'{rank:.1f}'}  expiries={len(points)}")


def run_days(store, tickers, start, end, kind):
    run_id = store.start_run(kind, code_version())
    text, fetched_at = rates.fetch_csv()
    rate_table = rates.parse(text)
    store.save_rates({d: v for d, v in rate_table.items() if d >= start - dt.timedelta(days=10)},
                     rates.SOURCE, fetched_at)
    lines, fails = [], 0
    for t in tickers:
        raw = alpaca.fetch_bars(t, start - dt.timedelta(days=60))
        if raw.http_status == 200:
            store.save_bars(alpaca.parse_bars(raw, t), store.save_raw(run_id, raw))
            store.commit()
        closes = store.closes_upto(t, end)
        for day in weekdays(start, end):
            msg = compute_day(store, t, day, rate_table, run_id, closes)
            fails += msg.startswith("FAIL")
            line = f"{t} {day}  {msg}"
            print(line, flush=True)
            lines.append(line)
    store.finish_run(run_id, "ok" if fails == 0 else "partial",
                     f"{len(lines)} ticker-days, {fails} failed")
    return 0 if fails == 0 else 1


def compare(store, tickers) -> int:
    """Our Black-76 IV against Alpaca's on the latest stored Alpaca chain.

    Alpaca's per-contract IVs use their own underlying price and carry
    assumptions, which pushes call IVs one way and put IVs the other. Our
    forward comes from put-call parity on the same quotes. Averaging call and
    put IV at each strike cancels that forward difference, so the check
    compares the call/put average (limit 1 vol point) and also reports the
    one-sided gaps for information."""
    text, _ = rates.fetch_csv()
    rate_table = rates.parse(text)
    worst = 0.0
    with store.conn.cursor() as cur:
        cur.execute("select max(r.run_id) from raw_responses r join option_quotes q "
                    "on q.raw_id = r.raw_id where q.source = 'alpaca'")
        (run_id,) = cur.fetchone()
        for t in tickers:
            cur.execute("select q.expiry, q.strike, q.option_right, q.as_of, q.bid, q.ask, q.iv "
                        "from option_quotes q join raw_responses r on r.raw_id = q.raw_id "
                        "where r.run_id = %s and q.ticker = %s and q.source = 'alpaca'", (run_id, t))
            rows = cur.fetchall()
            if not rows:
                print(f"{t}: no Alpaca quotes in run {run_id}")
                continue
            day = max(x[3] for x in rows).astimezone(NY).date()
            r = rates.rate_on(rate_table, day)
            spot = store.closes_upto(t, day)[-1][1]
            by_exp: dict = {}
            for e, k, side, as_of, b, a, iv in rows:
                if b is not None and a is not None and b > 0:
                    by_exp.setdefault(e, {}).setdefault(float(k), {})[side] = (
                        (float(b) + float(a)) / 2, None if iv is None else float(iv), as_of)
            avg_diffs, one_sided = [], {"call": [], "put": []}
            for e, strikes in by_exp.items():
                as_of = max(v[2] for sides in strikes.values() for v in sides.values())
                T = vol.year_fraction(as_of, e)
                pairs = [(k, v.get("call", (None,))[0], v.get("put", (None,))[0])
                         for k, v in strikes.items()]
                F = pricing.forward_from_parity(pairs, T, r, spot)
                if F is None:
                    continue
                for k, sides in strikes.items():
                    if abs(k / F - 1) > 0.05:
                        continue
                    ours = {}
                    for side, (mid, theirs, _) in sides.items():
                        iv = pricing.implied_vol(mid, F, k, T, r, side)
                        if iv is not None and theirs is not None:
                            ours[side] = (iv, theirs)
                            one_sided[side].append(iv - theirs)
                    if len(ours) == 2:
                        o = (ours["call"][0] + ours["put"][0]) / 2
                        a_ = (ours["call"][1] + ours["put"][1]) / 2
                        avg_diffs.append(abs(o - a_))
            if avg_diffs:
                med = statistics.median(avg_diffs)
                p90 = sorted(avg_diffs)[int(0.9 * len(avg_diffs))]
                worst = max(worst, med)
                side_txt = ", ".join(f"{s_} {statistics.median(v) * 100:+.2f}"
                                     for s_, v in one_sided.items() if v)
                print(f"{t}: {len(avg_diffs)} strikes within 5% of the forward; call/put-average "
                      f"gap median {med * 100:.2f}, 90th pct {p90 * 100:.2f} vol points "
                      f"(one-sided medians, ours minus Alpaca: {side_txt})")
            else:
                print(f"{t}: nothing comparable")
    verdict = "PASS" if worst <= 0.01 else "FAIL"
    print(f"{verdict}  worst median call/put-average gap {worst * 100:.2f} vol points (limit 1.00)")
    return 0 if verdict == "PASS" else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["backfill", "daily", "compare"])
    ap.add_argument("--tickers", nargs="+", default=DEFAULT_TICKERS)
    ap.add_argument("--start", type=dt.date.fromisoformat)
    ap.add_argument("--end", type=dt.date.fromisoformat)
    args = ap.parse_args(argv)
    load_env(Path.cwd() / ".env")
    from .store import Store
    store = Store()
    today = dt.datetime.now(NY).date()
    if args.mode == "compare":
        return compare(store, args.tickers)
    if args.mode == "daily":
        # ThetaData builds the end-of-day report around 17:15 ET, so after
        # 17:45 on a weekday "daily" means today; before that, the last weekday.
        now = dt.datetime.now(NY)
        day = today if today.weekday() < 5 and now.time() >= dt.time(17, 45) else previous_weekday(today)
        return run_days(store, args.tickers, day, day, "daily")
    if not args.start:
        sys.exit("backfill needs --start")
    return run_days(store, args.tickers, args.start, args.end or previous_weekday(today), "backfill")


if __name__ == "__main__":
    raise SystemExit(main())
