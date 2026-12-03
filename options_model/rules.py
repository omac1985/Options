"""The rules engine (step 4). Pure functions: stored data in, a decision out.

For one ticker on one trading day the engine runs the design's steps in
order (data gate, signals, strategy table, events, expiry, strikes,
liquidity, credit/debit limits, sizing) and stops at the first step that
fails, giving "no trade" with the reason. Nothing here touches the network
or the database, so the same inputs always give the same output and the
backtest can call exactly this code.

Thresholds live in rules_v1.json, never in this file.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from . import pricing, vol
from .models import OptionQuote

CONFIG_PATH = Path(__file__).with_name("rules_v1.json")
# The rules used for forward paper trading: the tuned winner, frozen on 3 Dec
# 2026. Any change to it starts a new rules_name and restarts the paper clock.
LIVE_CONFIG_PATH = Path(__file__).with_name("rules_v2.json")


def load_config(path: Path = CONFIG_PATH) -> dict:
    cfg = json.loads(path.read_text())
    cfg["_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()[:12]
    return cfg


# ---------------------------------------------------------------- inputs

@dataclass(frozen=True)
class Signals:
    ticker: str
    trade_date: dt.date
    spot: float
    spot_source: str
    iv30: float | None
    iv_rank: float | None
    rv20: float | None
    rate: float
    closes: tuple[float, ...]          # oldest first, up to and including trade_date
    vol_source: str                    # e.g. "daily_vol thetadata vol-1"
    vol_computed_at: str


@dataclass
class Decision:
    ticker: str
    trade_date: dt.date
    trade: dict | None = None          # filled only when every step passed
    reason: str | None = None          # why there is no trade
    fired: list[str] = field(default_factory=list)

    def stop(self, reason: str) -> "Decision":
        self.reason = reason
        return self


# --------------------------------------------------------------- signals

def trend(closes, cfg) -> tuple[str | None, float | None]:
    n = cfg["signals"]["sma_days"]
    if len(closes) < n:
        return None, None
    sma = sum(closes[-n:]) / n
    gap = closes[-1] / sma - 1
    band = cfg["signals"]["trend_band"]
    return ("up" if gap > band else "down" if gap < -band else "neutral"), sma


def choose_strategy(iv_rank: float, iv: float, rv: float, tr: str, cfg) -> str | None:
    """The design's strategy table. With signals.premium_only the debit
    rows are switched off."""
    s = cfg["signals"]
    if iv_rank >= s["iv_rank_high"] and iv > rv:
        return {"up": "put_credit_spread", "down": "call_credit_spread",
                "neutral": "iron_condor"}[tr]
    if iv_rank <= s["iv_rank_low"] and not s.get("premium_only", False):
        return {"up": "call_debit_spread", "down": "put_debit_spread"}.get(tr)
    return None


SHORT_CALL_STRATEGIES = ("call_credit_spread", "iron_condor", "call_debit_spread")


def has_short_call(strategy: str) -> bool:
    return strategy in SHORT_CALL_STRATEGIES


def exdiv_blocks(strategy: str, cfg) -> bool:
    """Whether the ex-dividend check applies to this strategy. Default: every
    strategy with a short call; events.exdiv_block_strategies narrows it."""
    return strategy in cfg["events"].get("exdiv_block_strategies", SHORT_CALL_STRATEGIES)


def exdiv_overlap(start: dt.date, expiry: dt.date, cfg, ticker: str | None = None) -> dt.date | None:
    """First day of a possible ex-dividend window inside (start, expiry], or None.
    events.exdiv_schedule[ticker] is "quarterly" (default: the month/day
    window below), "monthly" (pays every month: always overlaps) or "none"."""
    ev = cfg["events"]
    sched = ev.get("exdiv_schedule", {}).get(ticker, "quarterly")
    if sched == "none":
        return None
    if sched == "monthly":
        return start + dt.timedelta(days=1)
    lo, hi = ev["exdiv_window_days"]
    for year in range(start.year, expiry.year + 1):
        for m in ev["exdiv_months"]:
            w0, w1 = dt.date(year, m, lo), dt.date(year, m, hi)
            if w1 > start and w0 <= expiry:
                return max(w0, start + dt.timedelta(days=1))
    return None


# ---------------------------------------------------------------- expiry

def is_monthly(expiry: dt.date, available: set[dt.date]) -> bool:
    """Third Friday of the month, or the Thursday before it when that
    Friday is a market holiday (no Friday expiry listed)."""
    if 15 <= expiry.day <= 21 and expiry.weekday() == 4:
        return True
    if 14 <= expiry.day <= 20 and expiry.weekday() == 3:
        return (expiry + dt.timedelta(days=1)) not in available
    return False


def pick_expiry(expiries: set[dt.date], day: dt.date, cfg) -> dt.date | None:
    e = cfg["expiry"]
    ok = [x for x in expiries if e["min_days"] <= (x - day).days <= e["max_days"]
          and (not e["monthly_only"] or is_monthly(x, expiries))]
    if not ok:
        return None
    return min(ok, key=lambda x: (abs((x - day).days - e["target_days"]), x))


# ----------------------------------------------------------------- chain

@dataclass(frozen=True)
class Leg:
    right: str
    strike: float
    bid: float
    ask: float
    mid: float
    iv: float
    delta: float
    source: str
    as_of: str


def price_chain(quotes: list[OptionQuote], expiry: dt.date, spot: float, r: float,
                as_of: dt.datetime, source: str) -> tuple[dict, float | None, float]:
    """{(right, strike): Leg} for one expiry, with our own IV and delta from
    Black-76 on the parity forward. Quotes with no usable mid or no IV are
    left out (fail closed)."""
    T = vol.year_fraction(as_of, expiry)
    by_k: dict[float, dict[str, OptionQuote]] = defaultdict(dict)
    for q in quotes:
        # Standard strikes only: odd strikes such as 444.78 are adjusted
        # contracts left over from a corporate action, with non-standard deliverables.
        if q.expiry == expiry and q.mid is not None and (q.strike * 2) == int(q.strike * 2):
            by_k[q.strike][q.option_right] = q
    pairs = [(k, s["call"].mid if "call" in s else None, s["put"].mid if "put" in s else None)
             for k, s in by_k.items()]
    F = pricing.forward_from_parity(pairs, T, r, spot)
    out = {}
    if F is None or T <= 0:
        return out, F, T
    for k, sides in by_k.items():
        for right, q in sides.items():
            iv = pricing.implied_vol(q.mid, F, k, T, r, right)
            if iv is None:
                continue
            out[(right, k)] = Leg(right, k, float(q.bid), float(q.ask), q.mid, iv,
                                  pricing.delta(F, k, T, r, iv, right, spot), source,
                                  q.as_of.isoformat())
    return out, F, T


def nearest_delta(legs: dict, right: str, target: float) -> Leg | None:
    cands = [l for (rt, _), l in legs.items() if rt == right]
    if not cands:
        return None
    return min(cands, key=lambda l: (abs(abs(l.delta) - target), l.strike))


# ------------------------------------------------------------- structures

def _vertical(short: Leg, long: Leg) -> dict:
    return {"short": short, "long": long}


def build(strategy: str, legs: dict, ticker: str, cfg, d: Decision) -> list[tuple[str, Leg]] | None:
    """Returns [(side, Leg)] with side 'sell' or 'buy', or None after
    recording why in d."""
    st = cfg["strikes"]
    miss = st["max_delta_miss"]

    def credit_side(right: str):
        short = nearest_delta(legs, right, st["credit_short_delta"])
        if short is None or abs(abs(short.delta) - st["credit_short_delta"]) > miss:
            d.stop(f"no {right} near {st['credit_short_delta']} delta")
            return None
        w = st["width"][ticker]
        k_long = short.strike - w if right == "put" else short.strike + w
        long = legs.get((right, k_long))
        if long is None:
            d.stop(f"no {right} at {k_long:g} for the ${w} wing")
            return None
        d.fired.append(f"short {right} {short.strike:g} at delta {short.delta:+.3f} "
                       f"(target {st['credit_short_delta']}), long {right} {k_long:g} (${w} wide)")
        return [("sell", short), ("buy", long)]

    def debit_side(right: str):
        buy = nearest_delta(legs, right, st["debit_long_delta"])
        sell = nearest_delta(legs, right, st["debit_short_delta"])
        for leg, tgt in ((buy, st["debit_long_delta"]), (sell, st["debit_short_delta"])):
            if leg is None or abs(abs(leg.delta) - tgt) > miss:
                d.stop(f"no {right} near {tgt} delta")
                return None
        if buy.strike == sell.strike:
            d.stop("debit legs landed on the same strike")
            return None
        cap = st.get("debit_max_width", {}).get(ticker)
        if cap is not None and abs(sell.strike - buy.strike) > cap:
            # Narrow the spread: sell the strike furthest from the long leg
            # that is still within the cap, on the same side as the delta pick.
            step = 1 if sell.strike > buy.strike else -1
            within = [l for (rt, k), l in legs.items() if rt == right
                      and 0 < (k - buy.strike) * step <= cap]
            if not within:
                d.stop(f"no {right} within ${cap:g} of the long {buy.strike:g}")
                return None
            sell = max(within, key=lambda l: abs(l.strike - buy.strike))
            d.fired.append(f"debit width capped at ${cap:g}")
        d.fired.append(f"buy {right} {buy.strike:g} at delta {buy.delta:+.3f}, "
                       f"sell {right} {sell.strike:g} at delta {sell.delta:+.3f}")
        return [("buy", buy), ("sell", sell)]

    if strategy == "put_credit_spread":
        return credit_side("put")
    if strategy == "call_credit_spread":
        return credit_side("call")
    if strategy == "iron_condor":
        p = credit_side("put")
        c = credit_side("call") if p else None
        return p + c if p and c else None
    if strategy == "call_debit_spread":
        return debit_side("call")
    if strategy == "put_debit_spread":
        return debit_side("put")
    raise ValueError(strategy)


def economics(strategy: str, legs: list[tuple[str, Leg]], cfg) -> dict:
    """Per-share prices; multiply by 100 per contract."""
    sign = {"sell": 1, "buy": -1}
    net_mid = sum(sign[s] * l.mid for s, l in legs)        # >0 = credit received
    net_spread = sum(l.ask - l.bid for _, l in legs)
    pen = cfg["fill"]["spread_penalty"] * net_spread
    credit = strategy.endswith("credit_spread") or strategy == "iron_condor"
    puts = sorted((l for _, l in legs if l.right == "put"), key=lambda l: l.strike)
    calls = sorted((l for _, l in legs if l.right == "call"), key=lambda l: l.strike)
    width = max((p[-1].strike - p[0].strike) for p in (puts, calls) if p)
    if credit:
        entry = round(net_mid - pen, 4)
        max_profit, max_loss = entry, width - entry
        bes = []
        if puts:
            bes.append(round(puts[-1].strike - entry, 4))   # short put is the higher put
        if calls:
            bes.append(round(calls[0].strike + entry, 4))   # short call is the lower call
    else:
        entry = round(-net_mid + pen, 4)
        max_profit, max_loss = width - entry, entry
        long = next(l for s, l in legs if s == "buy")
        bes = [round(long.strike + entry, 4) if long.right == "call" else round(long.strike - entry, 4)]
    return {"kind": "credit" if credit else "debit", "net_mid": round(abs(net_mid), 4),
            "net_bid_ask": round(net_spread, 4), "entry_price": entry, "width": width,
            "max_profit": round(max_profit, 4), "max_loss": round(max_loss, 4),
            "breakevens": sorted(bes)}


def exit_plan(eco: dict, expiry: dt.date, cfg) -> dict:
    ex = cfg["exits"]
    p = eco["entry_price"]
    if eco["kind"] == "credit":
        c = ex["credit"]
        tp = {"rule": "close when the spread costs this much or less to buy back",
              "value": round(p * (1 - c["take_profit_fraction_of_credit"]), 4)}
        sl = {"rule": "close when the spread costs this much or more to buy back",
              "value": round(p * (1 + c["stop_loss_multiple_of_credit"]), 4)}
    else:
        c = ex["debit"]
        tp = {"rule": "close when the spread is worth this much or more",
              "value": round(p * c["take_profit_multiple_of_cost"], 4)}
        sl = {"rule": "close when the spread is worth this much or less",
              "value": round(p * (1 - c["stop_loss_fraction_of_cost"]), 4)}
    dte = ex["time_exit_dte"]
    return {"take_profit": tp, "stop_loss": sl, "time_exit_dte": dte,
            "time_exit_date": (expiry - dt.timedelta(days=dte)).isoformat(),
            "checked": "once a day at the close"}


# ---------------------------------------------------------------- engine

def evaluate(sig: Signals, quotes: list[OptionQuote], chain_as_of: dt.datetime,
             chain_source: str, cfg, force_strategy: str | None = None) -> Decision:
    """All steps for one ticker and day. `quotes` have already passed
    checks.check_option. force_strategy skips the strategy table (used only
    by the random-entry benchmark); every other step still applies."""
    d = Decision(sig.ticker, sig.trade_date)
    g = cfg["data_gate"]

    # 1. data gate
    if sig.iv30 is None or sig.iv_rank is None or sig.rv20 is None:
        return d.stop("data gate: IV, IV rank or realised vol missing for the day")
    if not g["iv_min"] <= sig.iv30 <= g["iv_max"]:
        return d.stop(f"data gate: IV {sig.iv30:.3f} outside {g['iv_min']}-{g['iv_max']}")
    if (sig.trade_date - chain_as_of.date()).days > g["max_chain_age_days"] or not quotes:
        return d.stop("data gate: no option chain from the trade day")
    d.fired.append(f"data gate passed: IV {sig.iv30:.4f}, IV rank {sig.iv_rank:.1f}, "
                   f"RV20 {sig.rv20:.4f}, chain as of {chain_as_of.isoformat()}")

    # 2. signals
    tr, sma = trend(sig.closes, cfg)
    if tr is None:
        return d.stop(f"signals: fewer than {cfg['signals']['sma_days']} closes for the trend")
    d.fired.append(f"trend {tr}: close {sig.closes[-1]:.2f} vs {cfg['signals']['sma_days']}-day "
                   f"average {sma:.2f} (band {cfg['signals']['trend_band']:.0%})")
    d.fired.append(f"IV {'above' if sig.iv30 > sig.rv20 else 'at or below'} realised "
                   f"({sig.iv30:.4f} vs {sig.rv20:.4f})")

    # 3. strategy table
    strategy = force_strategy or choose_strategy(sig.iv_rank, sig.iv30, sig.rv20, tr, cfg)
    if strategy is None:
        s = cfg["signals"]
        return d.stop(f"strategy table: IV rank {sig.iv_rank:.1f} with IV "
                      f"{'above' if sig.iv30 > sig.rv20 else 'not above'} realised and a {tr} trend "
                      f"matches no row (sell premium needs rank >= {s['iv_rank_high']} and IV > RV; "
                      f"buy spreads need rank <= {s['iv_rank_low']} and a trend)")
    d.fired.append(f"strategy table -> {strategy}" if not force_strategy
                   else f"strategy forced to {strategy} (benchmark)")

    # 4. expiry
    expiry = pick_expiry({q.expiry for q in quotes}, sig.trade_date, cfg)
    if expiry is None:
        e = cfg["expiry"]
        return d.stop(f"expiry: no monthly expiry {e['min_days']}-{e['max_days']} days out")
    d.fired.append(f"expiry {expiry} ({(expiry - sig.trade_date).days} days, monthly)")

    # 5. events (ETFs: ex-dividend only)
    if exdiv_blocks(strategy, cfg):
        hit = exdiv_overlap(sig.trade_date, expiry, cfg, sig.ticker)
        if hit:
            return d.stop(f"events: possible ex-dividend window from {hit} before expiry "
                          f"{expiry}, and {strategy} has a short call")
        d.fired.append("events: no ex-dividend window before expiry")

    # 6. strikes
    legs_by_key, F, T = price_chain(quotes, expiry, sig.spot, sig.rate, chain_as_of, chain_source)
    if not legs_by_key:
        return d.stop("strikes: could not price the chain for that expiry")
    legs = build(strategy, legs_by_key, sig.ticker, cfg, d)
    if legs is None:
        d.reason = "strikes: " + d.reason
        return d

    # 7. liquidity
    lq = cfg["liquidity"]
    for side, l in legs:
        frac = (l.ask - l.bid) / l.mid
        if frac > lq["max_spread_fraction_of_mid"]:
            return d.stop(f"liquidity: {l.right} {l.strike:g} bid-ask {l.bid}-{l.ask} is "
                          f"{frac:.0%} of mid (limit {lq['max_spread_fraction_of_mid']:.0%})")
    d.fired.append(f"liquidity: every leg's bid-ask within {lq['max_spread_fraction_of_mid']:.0%} of mid")
    if not lq["require_open_interest"]:
        d.fired.append("open interest not checked: not in the free data (see config note)")

    # 8. price limits
    eco = economics(strategy, legs, cfg)
    st = cfg["strikes"]
    if eco["entry_price"] <= 0 or eco["max_loss"] <= 0:
        return d.stop("prices: spread has no positive cost or credit after the fill assumption")
    if eco["kind"] == "credit":
        frac = eco["entry_price"] / eco["width"]
        if frac < st["min_credit_fraction"]:
            return d.stop(f"prices: credit {eco['entry_price']:.2f} is {frac:.0%} of the "
                          f"{eco['width']:g} width (minimum {st['min_credit_fraction']:.0%})")
        score = frac
    else:
        frac = eco["entry_price"] / eco["width"]
        if frac > st["max_debit_fraction"]:
            return d.stop(f"prices: debit {eco['entry_price']:.2f} is {frac:.0%} of the "
                          f"{eco['width']:g} width (maximum {st['max_debit_fraction']:.0%})")
        score = 1 - frac
    d.fired.append(f"{eco['kind']} {eco['entry_price']:.2f} is {frac:.0%} of the {eco['width']:g} width")

    # 9. sizing
    sz = cfg["sizing"]
    budget = sz["account_usd"] * sz["max_loss_fraction"]
    per_contract = eco["max_loss"] * 100
    contracts = math.floor(budget / per_contract)
    if contracts < 1:
        return d.stop(f"sizing: one contract risks ${per_contract:.0f}, over the ${budget:.0f} limit")
    d.fired.append(f"sizing: {contracts} contract(s), max loss ${per_contract * contracts:.0f} "
                   f"(limit ${budget:.0f})")

    d.trade = {"strategy": strategy, "expiry": expiry, "legs": legs, "economics": eco,
               "contracts": contracts, "score": round(score, 6), "forward": F, "T": T,
               "exit_plan": exit_plan(eco, expiry, cfg)}
    return d


def select(decisions: list[Decision], open_trades: list[dict], cfg) -> list[Decision]:
    """Apply the portfolio limits and the fixed ranking. open_trades is a
    list of {"ticker": ...} for recommendations still open."""
    sz = cfg["sizing"]
    sector = cfg["sector"]
    n_open = len(open_trades)
    per_ticker = defaultdict(int)
    per_sector = defaultdict(int)
    for t in open_trades:
        per_ticker[t["ticker"]] += 1
        per_sector[sector.get(t["ticker"], t["ticker"])] += 1
    cands = sorted((d for d in decisions if d.trade),
                   key=lambda d: (-d.trade["score"], d.ticker))
    for d in cands:
        sec = sector.get(d.ticker, d.ticker)
        if n_open >= sz["max_open"]:
            d.reason, d.trade = f"portfolio: already {n_open} open trades (max {sz['max_open']})", None
        elif per_ticker[d.ticker] >= sz["max_per_ticker"]:
            d.reason, d.trade = f"portfolio: {d.ticker} already has an open trade", None
        elif per_sector[sec] >= sz["max_per_sector"]:
            d.reason, d.trade = f"portfolio: sector {sec} already has {per_sector[sec]} open", None
        else:
            n_open += 1
            per_ticker[d.ticker] += 1
            per_sector[sec] += 1
            d.fired.append(f"portfolio: slot {n_open} of {sz['max_open']}")
    return decisions


# ---------------------------------------------------------------- record

REQUIRED = {
    "identity": ["rec_id", "created_at", "rules_version", "config_sha256", "data_snapshot_id"],
    "underlying": ["ticker", "price", "price_source", "price_as_of"],
    "signals": ["iv_rank", "iv", "rv_20d", "trend", "sma_50", "next_earnings", "source", "as_of"],
    "trade": ["strategy", "expiry", "legs", "contracts"],
    "risk": ["entry_price", "max_profit", "max_loss", "max_loss_usd", "breakevens"],
    "exit_plan": ["take_profit", "stop_loss", "time_exit_dte", "time_exit_date"],
    "why": ["rules_fired", "rationale_text"],
}
LEG_FIELDS = ["side", "right", "strike", "bid", "ask", "mid", "delta", "iv", "source", "as_of"]


def rationale(sig: Signals, strategy: str, tr: str) -> str:
    """Plain-English reason built only from fields in the record."""
    rel = "above" if sig.iv30 > sig.rv20 else "below"
    what = {"put_credit_spread": "sell a put spread below the market",
            "call_credit_spread": "sell a call spread above the market",
            "iron_condor": "sell both a put spread and a call spread around the market",
            "call_debit_spread": "buy a call spread",
            "put_debit_spread": "buy a put spread"}[strategy]
    return (f"IV rank {sig.iv_rank:.1f} with IV {sig.iv30 * 100:.1f}% {rel} realised "
            f"{sig.rv20 * 100:.1f}% and a {tr} trend, so the rules {what}.")


def make_record(d: Decision, sig: Signals, rules_version: str, cfg, created_at: dt.datetime,
                snapshot: dict) -> dict:
    t = d.trade
    eco = t["economics"]
    tr, sma = trend(sig.closes, cfg)
    rec = {
        "identity": {"rec_id": f"{sig.ticker}-{sig.trade_date:%Y%m%d}-{rules_version}",
                     "created_at": created_at.isoformat(), "rules_version": rules_version,
                     "config_sha256": cfg["_sha256"], "data_snapshot_id": snapshot},
        "underlying": {"ticker": sig.ticker, "price": sig.spot, "price_source": sig.spot_source,
                       "price_as_of": sig.trade_date.isoformat()},
        "signals": {"iv_rank": round(sig.iv_rank, 2), "iv": round(sig.iv30, 6),
                    "rv_20d": round(sig.rv20, 6), "trend": tr, "sma_50": round(sma, 4),
                    "next_earnings": None, "next_earnings_note": "ETF: no earnings",
                    "source": sig.vol_source, "as_of": f"{sig.trade_date} close",
                    "computed_at": sig.vol_computed_at},
        "trade": {"strategy": t["strategy"], "expiry": t["expiry"].isoformat(),
                  "days_to_expiry": (t["expiry"] - sig.trade_date).days,
                  "forward": round(t["forward"], 4), "contracts": t["contracts"],
                  "legs": [{"side": s, "right": l.right, "strike": l.strike, "bid": l.bid,
                            "ask": l.ask, "mid": l.mid, "delta": round(l.delta, 4),
                            "iv": round(l.iv, 4), "open_interest": None, "source": l.source,
                            "as_of": l.as_of} for s, l in t["legs"]]},
        "risk": {"kind": eco["kind"], "entry_price": eco["entry_price"],
                 "entry_rule": f"mid {eco['net_mid']} worsened by {cfg['fill']['spread_penalty']:.0%} "
                               f"of the combined bid-ask {eco['net_bid_ask']}",
                 "width": eco["width"], "max_profit": eco["max_profit"], "max_loss": eco["max_loss"],
                 "max_profit_usd": round(eco["max_profit"] * 100 * t["contracts"], 2),
                 "max_loss_usd": round(eco["max_loss"] * 100 * t["contracts"], 2),
                 "breakevens": eco["breakevens"]},
        "exit_plan": t["exit_plan"],
        "why": {"rules_fired": list(d.fired), "rationale_text": rationale(sig, t["strategy"], tr)},
        "outcome": None,
    }
    validate(rec)
    return rec


def validate(rec: dict) -> None:
    """Reject any record with a missing or empty field (outcome excepted;
    next_earnings may be null only with a note)."""
    for group, names in REQUIRED.items():
        g = rec.get(group)
        if not isinstance(g, dict):
            raise ValueError(f"record missing group {group}")
        for n in names:
            if n not in g or (g[n] is None and not (n == "next_earnings" and g.get("next_earnings_note"))):
                raise ValueError(f"record missing {group}.{n}")
            if isinstance(g[n], (list, str)) and len(g[n]) == 0:
                raise ValueError(f"record has empty {group}.{n}")
    for leg in rec["trade"]["legs"]:
        for n in LEG_FIELDS:
            if leg.get(n) is None:
                raise ValueError(f"leg missing {n}")
    if "outcome" not in rec:
        raise ValueError("record missing outcome slot")
