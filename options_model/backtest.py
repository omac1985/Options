"""Backtest (step 5): replay the rules day by day over stored history and
grade every trade with the same grader used for paper trades.

  python -m options_model.backtest --start 2023-06-01 [--end 2026-12-02] [--seeds 20]

Day by day, using only data that existed at that day's close:
  1. mark open positions at the close and close any that hit an exit rule;
  2. run the rules on each ticker and open what passes, within the
     portfolio limits;
  3. record account equity (realised plus open positions at mid).

Benchmarks: SPY bought and held over the same days, and the same strategy
mix entered on random days (same tickers, strikes, sizing and exits;
`--seeds` runs). If the rules cannot beat random entry, the signals add
nothing.

Prints a summary and writes everything to output/backtest/<time>.json and
the backtests table. Nothing is written to recommendations; nothing trades.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import random
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

from . import grader, rules
from .engine import load_inputs
from .ingest import code_version, load_env, previous_weekday
from .timeutil import NY, now_utc
from .volrun import weekdays

STRATEGIES = ["put_credit_spread", "call_credit_spread", "iron_condor",
              "call_debit_spread", "put_debit_spread"]


class Book:
    """One portfolio: the rules, or one random-entry run."""

    def __init__(self, name: str, cfg: dict, rng: random.Random | None = None,
                 p_enter: float = 0.0, mix: dict | None = None):
        self.name, self.cfg, self.rng = name, cfg, rng
        self.p_enter, self.mix = p_enter, mix or {}
        self.open: list[grader.Position] = []
        self.closed: list[grader.Position] = []
        self.realised = 0.0
        self.equity: list[tuple] = []
        self.no_trade = Counter()

    def mark(self, day, day_data, closes):
        for p in list(self.open):
            got = day_data.get(p.ticker)
            marks = got[5] if isinstance(got, tuple) else {}
            if p.mark(day, marks, closes[p.ticker].get(day)):
                self.open.remove(p)
                self.closed.append(p)
                self.realised += p.outcome["pnl_usd"]

    def decide(self, day, day_data, version):
        decisions, ctx = [], {}
        for t, got in day_data.items():
            if isinstance(got, str):
                continue
            sig, quotes, as_of, source, snap, _ = got
            force = None
            if self.rng is not None:
                if self.rng.random() >= self.p_enter:
                    continue
                force = self.rng.choices(list(self.mix), weights=list(self.mix.values()))[0]
            d = rules.evaluate(sig, quotes, as_of, source, self.cfg, force_strategy=force)
            decisions.append(d)
            ctx[t] = (sig, snap)
        rules.select(decisions, [{"ticker": p.ticker} for p in self.open], self.cfg)
        created = dt.datetime.combine(day, dt.time(16, 0), tzinfo=NY)
        for d in decisions:
            if d.trade:
                sig, snap = ctx[d.ticker]
                rec = rules.make_record(d, sig, version, self.cfg, created, snap)
                self.open.append(grader.Position(rec))
            elif self.rng is None:
                self.no_trade[d.reason.split(":")[0]] += 1

    def close_day(self, day):
        self.equity.append((day, round(self.cfg["sizing"]["account_usd"] + self.realised
                                       + sum(p.unrealised_usd() for p in self.open), 2)))

    def trade_rows(self):
        return [{"rec_id": p.rec["identity"]["rec_id"], "ticker": p.ticker,
                 "strategy": p.rec["trade"]["strategy"], "entry_date": p.entry_date.isoformat(),
                 "expiry": p.rec["trade"]["expiry"], "entry_price": p.rec["risk"]["entry_price"],
                 "contracts": p.contracts, "max_loss_usd": p.rec["risk"]["max_loss_usd"],
                 **p.outcome} for p in self.closed]

    def summary(self, periods=None):
        rows = self.trade_rows()
        acct = self.cfg["sizing"]["account_usd"]
        out = {"all": grader.metrics(rows, self.equity, acct)}
        by = defaultdict(list)
        for r in rows:
            by[r["strategy"]].append(r)
        out["by_strategy"] = {k: grader.metrics(v, [], acct) for k, v in sorted(by.items())}
        out["by_exit"] = dict(Counter(r["exit_reason"] for r in rows))
        for label, (a, b) in (periods or {}).items():
            sub = [r for r in rows if a <= r["entry_date"] <= b]
            eq = [e for e in self.equity if a <= e[0].isoformat() <= b]
            out[label] = grader.metrics(sub, eq, acct)
        out["still_open"] = len(self.open)
        return out


def run(store, tickers, start, end, cfg, seeds: int, version: str, log=print):
    closes = {t: dict(store.closes_upto(t, end)) for t in tickers}
    days = list(weekdays(start, end))

    def replay(books):
        for i, day in enumerate(days):
            data = {t: load_inputs(store, t, day) for t in tickers}
            for b in books:
                b.mark(day, data, closes)
                b.decide(day, data, version)
                b.close_day(day)
            if i % 100 == 0:
                log(f"  {day}  " + "  ".join(f"{b.name}: {len(b.closed)} closed, {len(b.open)} open"
                                             for b in books[:2]))

    log("Pass 1: the rules")
    main = Book("rules", cfg)
    replay([main])
    entered = len(main.closed) + len(main.open)
    eligible = sum(1 for d in days for t in tickers if d in closes[t])
    mix = Counter(p.rec["trade"]["strategy"] for p in main.closed + main.open)
    books = []
    if seeds and entered:
        # Random entry tries more often than the rules trade, because many
        # random tries fail later steps (expiry, events, sizing) just as rule
        # picks do; the aim is a similar number of trades.
        p_enter = min(1.0, 3.0 * entered / max(eligible, 1))
        log(f"Pass 2: {seeds} random-entry runs (try rate {p_enter:.3f}, mix {dict(mix)})")
        books = [Book(f"random{s}", cfg, random.Random(s), p_enter, dict(mix)) for s in range(seeds)]
        replay(books)
    return main, books


def spy_hold(closes: dict, start, end, account: float) -> dict:
    pts = sorted((d, c) for d, c in closes.items() if start <= d <= end)
    if len(pts) < 2:
        return {}
    eq = [(d, account * c / pts[0][1]) for d, c in pts]
    m = grader.metrics([], eq, account)
    m["total_return_pct"] = round(100 * (pts[-1][1] / pts[0][1] - 1), 2)
    return m


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", type=dt.date.fromisoformat, required=True)
    ap.add_argument("--end", type=dt.date.fromisoformat)
    ap.add_argument("--tickers", nargs="+")
    ap.add_argument("--seeds", type=int, default=20)
    ap.add_argument("--config", type=Path, help="rules file (default: options_model/rules_v1.json)")
    ap.add_argument("--split", type=dt.date.fromisoformat,
                    help="first day of the held-out period (default: halfway)")
    args = ap.parse_args(argv)
    load_env(Path.cwd() / ".env")
    from .store import RetryingStore
    store = RetryingStore()
    cfg = rules.load_config(args.config) if args.config else rules.load_config()
    tickers = args.tickers or cfg["universe"]
    end = args.end or previous_weekday(dt.datetime.now(NY).date())
    version = f"{cfg['rules_name']}-{code_version()}-backtest"
    split = args.split or args.start + (end - args.start) / 2
    periods = {"first_half": (args.start.isoformat(), (split - dt.timedelta(days=1)).isoformat()),
               "second_half": (split.isoformat(), end.isoformat())}

    main_book, rand = run(store, tickers, args.start, end, cfg, args.seeds, version)
    acct = cfg["sizing"]["account_usd"]
    summary = {"rules": main_book.summary(periods), "no_trade_reasons": dict(main_book.no_trade)}
    if rand:
        exps = [b.summary()["all"].get("expectancy_pct_of_max_loss") for b in rand]
        exps = [e for e in exps if e is not None]
        rets = [b.summary()["all"].get("total_return_pct", 0.0) for b in rand]
        trades = [len(b.closed) for b in rand]
        mine = summary["rules"]["all"].get("expectancy_pct_of_max_loss")
        summary["random_entry"] = {
            "runs": len(rand), "median_trades": statistics.median(trades),
            "median_expectancy_pct_of_max_loss": round(statistics.median(exps), 2) if exps else None,
            "median_total_return_pct": round(statistics.median(rets), 2),
            "rules_beat_share_of_runs": round(sum(1 for e in exps if mine is not None and mine > e)
                                              / len(exps), 3) if exps else None}
    summary["spy_buy_and_hold"] = spy_hold(dict(store.closes_upto("SPY", end)), args.start, end, acct)

    stamp = now_utc().strftime("%Y%m%dT%H%M%SZ")
    path = Path("output/backtest") / f"{stamp}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    params = {"start": str(args.start), "end": str(end), "tickers": tickers, "seeds": args.seeds,
              "split": str(split), "rules_version": version, "config_sha256": cfg["_sha256"],
              "commission_per_contract": grader.COMMISSION_PER_CONTRACT}
    trades = main_book.trade_rows()
    payload = {"params": params, "summary": summary, "trades": trades,
               "equity": [(str(d), v) for d, v in main_book.equity]}
    path.write_text(json.dumps(payload, indent=2, default=str))
    store.save_backtest(version, params, summary, trades, payload["equity"])
    store.commit()

    print(json.dumps(summary, indent=2, default=str))
    print(f"\nWritten to {path} and the backtests table.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
