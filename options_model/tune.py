"""Step 6 tuning: run every variant in tuning_plan.md as its own portfolio
in one pass over the in-sample days, and print a table.

  python -m options_model.tune [--start 2023-06-01] [--end 2025-02-28]

Read-only: writes output/tuning/<time>.json and nothing to the database.
The variant list is fixed in tuning_plan.md; change both together or not at all.
"""

from __future__ import annotations

import argparse
import copy
import datetime as dt
import json
import sys
from pathlib import Path

from . import rules
from .backtest import Book
from .engine import load_inputs
from .ingest import code_version, load_env
from .timeutil import now_utc
from .volrun import weekdays

UNIVERSE = {
    "universe": ["SPY", "QQQ", "IWM", "DIA", "XLF", "GLD", "TLT", "XLE"],
    "sector": {"SPY": "us-large", "DIA": "us-large", "QQQ": "us-tech", "IWM": "us-small",
               "XLF": "us-financials", "XLE": "us-energy", "GLD": "gold", "TLT": "treasuries"},
    "strikes": {"width": {"SPY": 5, "QQQ": 5, "IWM": 5, "DIA": 5, "GLD": 5,
                          "XLE": 2, "TLT": 2, "XLF": 1}},
    "events": {"exdiv_schedule": {"SPY": "quarterly", "QQQ": "quarterly", "IWM": "quarterly",
                                  "XLF": "quarterly", "XLE": "quarterly",
                                  "DIA": "monthly", "TLT": "monthly", "GLD": "none"}},
}

WEEKLY = {"expiry": {"monthly_only": False}}
PER_TICKER_2 = {"sizing": {"max_per_ticker": 2, "max_per_sector": 3}}
EXDIV_CREDIT = {"events": {"exdiv_block_strategies": ["call_credit_spread", "iron_condor"]}}
PREMIUM = {"signals": {"premium_only": True}}
RANK40 = {"signals": {"iv_rank_high": 40}}
RANK30 = {"signals": {"iv_rank_high": 30}}
DEBIT_CAP = {"strikes": {"debit_max_width": {"SPY": 10, "QQQ": 10, "DIA": 10, "GLD": 10,
                                             "IWM": 8, "TLT": 4, "XLE": 4, "XLF": 2}}}
EXIT14 = {"exits": {"time_exit_dte": 14}}
DELTA20 = {"strikes": {"credit_short_delta": 0.20}}
OPEN8 = {"sizing": {"max_open": 8}}
MORE = [WEEKLY, PER_TICKER_2, EXDIV_CREDIT, DEBIT_CAP, OPEN8]

VARIANTS = [
    ("base", []),
    ("weekly", [WEEKLY]),
    ("per_ticker_2", [PER_TICKER_2]),
    ("exdiv_credit_only", [EXDIV_CREDIT]),
    ("premium_only", [PREMIUM]),
    ("rank_hi_40", [RANK40]),
    ("rank_hi_30", [RANK30]),
    ("debit_cap", [DEBIT_CAP]),
    ("time_exit_14", [EXIT14]),
    ("short_delta_20", [DELTA20]),
    ("max_open_8", [OPEN8]),
    ("more_trades", MORE),
    ("more_trades_premium", MORE + [PREMIUM]),
    ("more_trades_rank40", MORE + [RANK40]),
    ("more_trades_premium_rank40", MORE + [PREMIUM, RANK40]),
    ("more_trades_premium_exit14", MORE + [PREMIUM, EXIT14]),
]


def merge(base: dict, patch: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in patch.items():
        out[k] = merge(out.get(k, {}), v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def variant_config(base: dict, patches: list[dict]) -> dict:
    cfg = merge(base, UNIVERSE)
    for p in patches:
        cfg = merge(cfg, p)
    return cfg


def pick_winner(rows: list[dict], min_trades: int = 30) -> tuple[dict | None, int]:
    for bar in (min_trades, 20):
        ok = [r for r in rows if r["trades"] >= bar and r.get("expectancy_pct_of_max_loss") is not None]
        if ok:
            return max(ok, key=lambda r: (r["expectancy_pct_of_max_loss"], r["trades"])), bar
    return None, min_trades


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", type=dt.date.fromisoformat, default=dt.date(2023, 6, 1))
    ap.add_argument("--end", type=dt.date.fromisoformat, default=dt.date(2025, 2, 28))
    args = ap.parse_args(argv)
    load_env(Path.cwd() / ".env")
    from .store import RetryingStore
    store = RetryingStore()
    base = rules.load_config()
    books = []
    for name, patches in VARIANTS:
        cfg = variant_config(base, patches)
        cfg["rules_name"] = f"tune-{name}"
        books.append(Book(name, cfg))
    tickers = UNIVERSE["universe"]
    closes = {t: dict(store.closes_upto(t, args.end)) for t in tickers}
    days = list(weekdays(args.start, args.end))
    version = f"tune-{code_version()}"
    for i, day in enumerate(days):
        data = {t: load_inputs(store, t, day) for t in tickers}
        for b in books:
            b.mark(day, data, closes)
            b.decide(day, data, version)
            b.close_day(day)
        if i % 50 == 0:
            print(f"  {day}  " + "  ".join(f"{b.name}:{len(b.closed)}" for b in books[:4]), flush=True)

    rows = []
    for b in books:
        s = b.summary()
        rows.append({"variant": b.name, **s["all"], "still_open": s["still_open"],
                     "by_strategy": {k: (v["trades"], v.get("total_pnl_usd"))
                                     for k, v in s["by_strategy"].items()},
                     "no_trade": dict(b.no_trade.most_common(5))})
    winner, bar = pick_winner(rows)
    print(f"\nIn-sample {args.start} to {args.end}, {len(days)} weekdays, {len(tickers)} tickers")
    print(f"{'variant':30} {'trades':>6} {'win%':>6} {'exp%ML':>7} {'P&L $':>9} {'ret%':>6} {'maxDD%':>7} {'sharpe':>7} open")
    for r in rows:
        print(f"{r['variant']:30} {r['trades']:>6} {100 * r.get('win_rate', 0):>6.1f} "
              f"{r.get('expectancy_pct_of_max_loss', float('nan')):>7.2f} "
              f"{r.get('total_pnl_usd', 0):>9.2f} {r.get('total_return_pct', 0):>6.2f} "
              f"{r.get('max_drawdown_pct', float('nan')):>7.2f} {str(r.get('sharpe')):>7} {r['still_open']}")
    print(f"\nWinner (most expectancy with >= {bar} trades): "
          f"{winner['variant'] if winner else 'none'}")

    path = Path("output/tuning") / f"{now_utc():%Y%m%dT%H%M%SZ}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"start": str(args.start), "end": str(args.end),
                                "rows": rows, "winner": winner and winner["variant"],
                                "min_trades_used": bar,
                                "configs": {n: variant_config(base, p) for n, p in VARIANTS}},
                               indent=2, default=str))
    print(f"Written to {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
