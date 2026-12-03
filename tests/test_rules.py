import datetime as dt
import math

import pytest

from options_model import pricing, rules
from options_model.models import OptionQuote
from options_model.timeutil import NY

CFG = rules.load_config()
DAY = dt.date(2026, 10, 7)                     # a Wednesday
AS_OF = dt.datetime.combine(DAY, dt.time(17, 15), tzinfo=NY)
MONTHLY = dt.date(2026, 11, 20)                # third Friday, 44 days out
WEEKLY = dt.date(2026, 11, 13)


def chain(spot=100.0, sigma=0.25, r=0.04, expiries=(WEEKLY, MONTHLY), half_spread=0.02,
          strikes=range(70, 131)):
    from options_model import vol
    out = []
    for e in expiries:
        T = vol.year_fraction(AS_OF, e)
        F = spot * math.exp(r * T)
        for k in strikes:
            for right in ("call", "put"):
                p = pricing.price(F, k, T, r, sigma, right)
                if p < 0.05:
                    continue
                out.append(OptionQuote("SPY", e, float(k), right, AS_OF, round(p - half_spread, 2),
                                       round(p + half_spread, 2), None, None, None, None, None,
                                       None, None, "thetadata", AS_OF))
    return out


def signals(iv_rank=60.0, iv=0.25, rv=0.15, trend="up", spot=100.0):
    base = {"up": 90.0, "down": 110.0, "neutral": 100.0}[trend]
    closes = tuple([base] * 49 + [spot])
    return rules.Signals("SPY", DAY, spot, "alpaca:iex", iv, iv_rank, rv, 0.04, closes,
                         "daily_vol thetadata vol-1", AS_OF.isoformat())


def test_strategy_table():
    c = CFG
    assert rules.choose_strategy(60, 0.25, 0.15, "up", c) == "put_credit_spread"
    assert rules.choose_strategy(60, 0.25, 0.15, "down", c) == "call_credit_spread"
    assert rules.choose_strategy(60, 0.25, 0.15, "neutral", c) == "iron_condor"
    assert rules.choose_strategy(60, 0.15, 0.25, "up", c) is None       # IV below realised
    assert rules.choose_strategy(20, 0.15, 0.25, "up", c) == "call_debit_spread"
    assert rules.choose_strategy(20, 0.15, 0.25, "down", c) == "put_debit_spread"
    assert rules.choose_strategy(20, 0.15, 0.25, "neutral", c) is None
    assert rules.choose_strategy(40, 0.25, 0.15, "up", c) is None


def test_trend_band():
    assert rules.trend([100.0] * 49 + [102.5], CFG)[0] == "up"
    assert rules.trend([100.0] * 49 + [101.0], CFG)[0] == "neutral"
    assert rules.trend([100.0] * 49 + [97.0], CFG)[0] == "down"
    assert rules.trend([100.0] * 10, CFG)[0] is None


def test_monthly_expiry_pick():
    avail = {WEEKLY, MONTHLY, dt.date(2026, 10, 16), dt.date(2026, 12, 18)}
    assert rules.pick_expiry(avail, DAY, CFG) == MONTHLY
    # Thursday monthly when the Friday is a holiday (Good Friday 2026-04-03 is not
    # a third Friday, so use a made-up case): Thursday 18th, no Friday 19th listed
    assert rules.is_monthly(dt.date(2026, 6, 18), {dt.date(2026, 6, 18)})
    assert not rules.is_monthly(dt.date(2026, 6, 18), {dt.date(2026, 6, 18), dt.date(2026, 6, 19)})
    assert rules.pick_expiry({WEEKLY}, DAY, CFG) is None


def test_adjusted_strikes_ignored():
    q = chain()
    odd = [OptionQuote("SPY", MONTHLY, 95.37, "put", AS_OF, 1.0, 1.04, None, None, None, None,
                       None, None, None, "t", AS_OF)]
    legs, F, T = rules.price_chain(q + odd, MONTHLY, 100.0, 0.04, AS_OF, "x")
    assert ("put", 95.37) not in legs and ("put", 95.0) in legs


def test_exdiv_window():
    assert rules.exdiv_overlap(dt.date(2026, 11, 10), dt.date(2026, 12, 18), CFG) == dt.date(2026, 12, 10)
    assert rules.exdiv_overlap(DAY, MONTHLY, CFG) is None
    assert rules.exdiv_overlap(dt.date(2026, 12, 29), dt.date(2027, 2, 5), CFG) is None


def test_put_credit_spread_end_to_end():
    d = rules.evaluate(signals(), chain(), AS_OF, "thetadata:eod raw_id=1", CFG)
    assert d.trade, d.reason
    t = d.trade
    assert t["strategy"] == "put_credit_spread" and t["expiry"] == MONTHLY
    (s1, short), (s2, long) = t["legs"]
    assert (s1, s2) == ("sell", "buy") and short.right == long.right == "put"
    assert abs(abs(short.delta) - 0.25) < 0.05
    assert long.strike == short.strike - 5
    e = t["economics"]
    # fill: mid credit less 25% of the combined 0.08 bid-ask
    assert e["entry_price"] == pytest.approx(short.mid - long.mid - 0.25 * 0.08, abs=1e-4)
    assert e["max_loss"] == pytest.approx(5 - e["entry_price"])
    assert e["breakevens"] == [pytest.approx(short.strike - e["entry_price"])]
    assert t["contracts"] == math.floor(500 / (e["max_loss"] * 100))
    assert t["exit_plan"]["time_exit_date"] == "2026-10-30"
    rec = rules.make_record(d, signals(), "rules-1-test", CFG,
                            dt.datetime(2026, 10, 7, 22, tzinfo=dt.timezone.utc),
                            {"chain_raw_id": 1})
    assert rec["identity"]["rec_id"] == "SPY-20261007-rules-1-test"
    assert rec["outcome"] is None
    assert "IV rank 60.0" in rec["why"]["rationale_text"]


def test_iron_condor_and_debit():
    d = rules.evaluate(signals(trend="neutral"), chain(), AS_OF, "x", CFG)
    assert d.trade and d.trade["strategy"] == "iron_condor" and len(d.trade["legs"]) == 4
    e = d.trade["economics"]
    assert e["width"] == 5 and len(e["breakevens"]) == 2
    d = rules.evaluate(signals(iv_rank=10, iv=0.15, rv=0.20, trend="down"),
                       chain(sigma=0.15), AS_OF, "x", CFG)
    assert d.trade, d.reason
    assert d.trade["strategy"] == "put_debit_spread"
    (sb, buy), (ss, sell) = d.trade["legs"]
    assert sb == "buy" and buy.strike > sell.strike
    assert d.trade["economics"]["kind"] == "debit"


def test_fail_closed_steps():
    assert "data gate" in rules.evaluate(signals(iv_rank=None), chain(), AS_OF, "x", CFG).reason
    assert "strategy table" in rules.evaluate(signals(iv_rank=40), chain(), AS_OF, "x", CFG).reason
    assert "expiry" in rules.evaluate(signals(), chain(expiries=(WEEKLY,)), AS_OF, "x", CFG).reason
    wide = rules.evaluate(signals(), chain(half_spread=0.15), AS_OF, "x", CFG)
    assert wide.reason.startswith("liquidity")
    # a call credit spread across December's ex-dividend window is blocked
    late = rules.Signals("SPY", dt.date(2026, 11, 10), 100.0, "a", 0.25, 60.0, 0.15, 0.04,
                         tuple([110.0] * 49 + [100.0]), "v", "t")
    as_of = dt.datetime.combine(late.trade_date, dt.time(17, 15), tzinfo=NY)
    q = [OptionQuote("SPY", dt.date(2026, 12, 18), x.strike, x.option_right, as_of, x.bid, x.ask,
                     None, None, None, None, None, None, None, "t", as_of) for x in chain()]
    assert rules.evaluate(late, q, as_of, "x", CFG).reason.startswith("events")


def test_select_limits_and_ranking():
    a = rules.Decision("SPY", DAY, trade={"score": 0.2})
    b = rules.Decision("QQQ", DAY, trade={"score": 0.3})
    c = rules.Decision("IWM", DAY, trade={"score": 0.2})
    rules.select([a, b, c], [{"ticker": "SPY"}], CFG)
    assert a.trade is None and "already has an open trade" in a.reason
    assert b.trade and c.trade
    x = rules.Decision("IWM", DAY, trade={"score": 0.5})
    rules.select([x], [{"ticker": t} for t in ["A", "B", "C", "D", "E"]], CFG)
    assert x.trade is None and "open trades" in x.reason


def test_validate_rejects_missing():
    d = rules.evaluate(signals(), chain(), AS_OF, "x", CFG)
    rec = rules.make_record(d, signals(), "v", CFG, dt.datetime.now(dt.timezone.utc), {"a": 1})
    rec["underlying"]["price_source"] = None
    with pytest.raises(ValueError):
        rules.validate(rec)
