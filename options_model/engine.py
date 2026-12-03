"""Run the rules engine on stored data.

  python -m options_model.engine run                 # latest stored day; logs to the database
  python -m options_model.engine dry [--date D]      # print what it would do; stores nothing
  python -m options_model.engine dry --start 2025-01-02 --end 2025-03-31   # replay a range, print only
  python -m options_model.engine grade               # score logged trades that have closed

`run` logs a recommendation only for the latest trading day, and only
before the next market open, so every logged trade was written before the
market could move. Older days are for `dry` (and the step 5 backtest).
Each run also writes the day's records to output/recs/<date>.json.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from collections import Counter
from pathlib import Path

from . import rules, vol
from .checks import check_option
from .ingest import code_version, load_env
from .models import RawResponse
from .sources import thetadata
from .timeutil import NY, now_utc
from .volrun import QUOTE_SOURCE, weekdays

STRIKE_BAND = 0.20
MARKET_OPEN = dt.time(9, 30)


def next_open(day: dt.date) -> dt.datetime:
    d = day + dt.timedelta(days=1)
    while d.weekday() >= 5:
        d += dt.timedelta(days=1)
    return dt.datetime.combine(d, MARKET_OPEN, tzinfo=NY)


def load_inputs(store, ticker: str, day: dt.date):
    """Signals and checked quotes for one ticker-day from the store, or a
    reason string when something is missing (fail closed)."""
    row = store.daily_vol_row(ticker, day, QUOTE_SOURCE, vol.METHOD_VERSION)
    if row is None:
        return "no daily_vol row for the day (run volrun first)"
    if not row["raw_path"]:
        return "daily_vol row has no raw option chain"
    try:
        body = store.read_raw(row["raw_path"])
    except FileNotFoundError:
        return f"raw chain file {row['raw_path']} not in the archive"
    raw = RawResponse(QUOTE_SOURCE, "", row["computed_at"], 200, body)
    check_time = dt.datetime.combine(day, dt.time(18, 0), tzinfo=NY)
    spot = row["spot"]
    parsed = thetadata.parse_eod(raw, ticker, day)
    quotes = [q for q in parsed
              if abs(q.strike / spot - 1) <= STRIKE_BAND and check_option(q, check_time) is None]
    if not quotes:
        return "no usable option quotes in the stored chain"
    closes = [c for _, c in store.closes_upto(ticker, day)]
    sig = rules.Signals(ticker=ticker, trade_date=day, spot=spot, spot_source=row["spot_source"],
                        iv30=row["iv30"], iv_rank=row["iv_rank"], rv20=row["rv20"],
                        rate=row["rate"], closes=tuple(closes),
                        vol_source=f"daily_vol {QUOTE_SOURCE} {vol.METHOD_VERSION}",
                        vol_computed_at=row["computed_at"].isoformat())
    chain_as_of = max(q.as_of for q in quotes)
    source = f"thetadata:eod raw_id={row['raw_id']}"
    snap = {"daily_vol": f"{ticker}/{day}/{QUOTE_SOURCE}/{vol.METHOD_VERSION}",
            "chain_raw_id": row["raw_id"]}
    marks = {(q.expiry, q.option_right, q.strike): (q.bid, q.ask) for q in parsed}
    return sig, quotes, chain_as_of, source, snap, marks


def decide_day(store, tickers, day, cfg, open_trades):
    decisions, ctx = [], {}
    for t in tickers:
        got = load_inputs(store, t, day)
        if isinstance(got, str):
            decisions.append(rules.Decision(t, day, reason=f"data gate: {got}"))
            continue
        sig, quotes, as_of, source, snap, _ = got
        d = rules.evaluate(sig, quotes, as_of, source, cfg)
        decisions.append(d)
        ctx[t] = (sig, snap)
    rules.select(decisions, open_trades, cfg)
    return decisions, ctx


def summarise(d: rules.Decision) -> str:
    if d.trade:
        t, e = d.trade, d.trade["economics"]
        legs = " / ".join(f"{s} {l.right} {l.strike:g}" for s, l in t["legs"])
        return (f"TRADE {t['strategy']} {t['expiry']} [{legs}] {e['kind']} {e['entry_price']:.2f} "
                f"x{t['contracts']}, max loss ${e['max_loss'] * 100 * t['contracts']:.0f}")
    return f"no trade: {d.reason}"


def grade(store, latest: dt.date) -> int:
    """Walk each ungraded recommendation forward day by day with the same
    grader the backtest uses, and store an outcome once an exit rule fires."""
    from . import grader
    n_closed = 0
    for rec in store.ungraded():
        pos = grader.Position(rec)
        closes = dict(store.closes_upto(pos.ticker, latest))
        day = pos.entry_date + dt.timedelta(days=1)
        while day <= latest and pos.outcome is None:
            if day.weekday() < 5:
                got = load_inputs(store, pos.ticker, day)
                marks = got[5] if isinstance(got, tuple) else {}
                pos.mark(day, marks, closes.get(day))
            day += dt.timedelta(days=1)
        rid = rec["identity"]["rec_id"]
        if pos.outcome:
            store.save_outcome(rid, pos.outcome)
            store.commit()
            n_closed += 1
            o = pos.outcome
            print(f"{rid}: closed {o['exit_date']} ({o['exit_reason']}), P&L ${o['pnl_usd']:+.2f}")
        else:
            print(f"{rid}: still open, marked ${pos.unrealised_usd():+.2f} at mid "
                  f"({len(pos.marks)} closes checked)")
    print(f"{n_closed} trade(s) graded.")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["run", "dry", "grade"])
    ap.add_argument("--tickers", nargs="+")
    ap.add_argument("--date", type=dt.date.fromisoformat)
    ap.add_argument("--start", type=dt.date.fromisoformat)
    ap.add_argument("--end", type=dt.date.fromisoformat)
    ap.add_argument("--json", action="store_true", help="dry: print full records")
    ap.add_argument("--config", type=Path, default=rules.LIVE_CONFIG_PATH,
                    help="rules file (default: the frozen paper-trading rules, rules_v2.json)")
    args = ap.parse_args(argv)
    load_env(Path.cwd() / ".env")
    from .store import Store
    store = Store()
    cfg = rules.load_config(args.config)
    tickers = args.tickers or cfg["universe"]
    rules_version = f"{cfg['rules_name']}-{code_version()}"
    now = now_utc()

    with store.conn.cursor() as cur:
        cur.execute("select max(trade_date) from daily_vol where quote_source = %s "
                    "and method_version = %s", (QUOTE_SOURCE, vol.METHOD_VERSION))
        (latest,) = cur.fetchone()

    if args.mode == "grade":
        return grade(store, latest)

    if args.mode == "dry":
        if args.start:
            days = list(weekdays(args.start, args.end or latest))
        else:
            days = [args.date or latest]
        tally = Counter()
        for day in days:
            # Replays ignore open trades from earlier replay days; the step 5
            # backtest tracks positions properly.
            decisions, ctx = decide_day(store, tickers, day, cfg, [])
            for d in decisions:
                if d.reason and d.reason.startswith("data gate: no daily_vol row"):
                    continue
                tally[d.trade["strategy"] if d.trade else d.reason.split(":")[0]] += 1
                print(f"{day} {d.ticker}  {summarise(d)}")
                if args.json and d.trade:
                    sig, snap = ctx[d.ticker]
                    rec = rules.make_record(d, sig, rules_version + "-dry", cfg, now, snap)
                    print(json.dumps(rec, indent=2, default=str))
        if len(days) > 1:
            print("\nTotals:", ", ".join(f"{k} {v}" for k, v in tally.most_common()))
        return 0

    # run: latest day only, and only before the next open
    day = latest
    if now > next_open(day):
        print(f"Latest stored day is {day}; the market has opened since "
              f"({next_open(day).isoformat()}), so nothing is logged. Run volrun daily first.")
        return 1
    run_id = store.start_run("daily", rules_version)  # code_version column carries rules-N-<commit>
    open_trades = store.open_trades(day)
    decisions, ctx = decide_day(store, tickers, day, cfg, open_trades)
    out, lines = [], []
    for d in decisions:
        if store.has_decision(d.ticker, day, rules_version):
            lines.append(f"{d.ticker} {day}  already decided under {rules_version}")
            continue
        rec_id = None
        if d.trade:
            sig, snap = ctx[d.ticker]
            rec = rules.make_record(d, sig, rules_version, cfg, now, snap)
            store.save_recommendation(rec, run_id)
            rec_id = rec["identity"]["rec_id"]
            out.append(rec)
        store.save_decision(d.ticker, day, rules_version, run_id,
                            "trade" if d.trade else "no_trade", d.reason, d.fired, rec_id)
        store.commit()
        lines.append(f"{d.ticker} {day}  {summarise(d)}")
    path = Path("output/recs") / f"{day}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"trade_date": str(day), "rules_version": rules_version,
                                "open_before": [t["rec_id"] for t in open_trades],
                                "decisions": [{"ticker": d.ticker, "trade": bool(d.trade),
                                               "reason": d.reason, "rules_fired": d.fired}
                                              for d in decisions],
                                "records": out}, indent=2, default=str))
    store.finish_run(run_id, "ok", "\n".join(lines))
    print("\n".join(lines))
    print(f"Run {run_id}: {len(out)} recommendation(s) logged; file {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
