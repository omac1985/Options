import datetime as dt

import pytest

from options_model import backtest, grader, rules
from tests.test_rules import AS_OF, CFG, DAY, MONTHLY, chain, signals


def put_spread_record():
    d = rules.evaluate(signals(), chain(), AS_OF, "x", CFG)
    assert d.trade
    return rules.make_record(d, signals(), "t", CFG, AS_OF, {"a": 1})


def marks(spot, sigma=0.25, day=DAY + dt.timedelta(days=1), half_spread=0.02):
    """Every strike priced with Black-76, bid floored at 0, like a real chain."""
    import math
    from options_model import pricing, vol
    as_of = dt.datetime.combine(day, dt.time(17, 15), tzinfo=AS_OF.tzinfo)
    T = vol.year_fraction(as_of, MONTHLY)
    F = spot * math.exp(0.04 * T)
    out = {}
    for k in range(60, 141):
        for right in ("call", "put"):
            p = pricing.price(F, k, T, 0.04, sigma, right)
            out[(MONTHLY, right, float(k))] = (round(max(p - half_spread, 0.0), 2),
                                               round(p + half_spread, 2))
    return out


def test_take_profit_when_market_rises():
    rec = put_spread_record()
    p = grader.Position(rec)
    day = DAY + dt.timedelta(days=1)
    assert p.mark(DAY, marks(100), 100) is None                  # entry day is never marked
    out = p.mark(day, marks(112, day=day), 112)
    assert out and out["exit_reason"] == "take_profit"
    assert out["pnl_usd"] > 0
    entry = rec["risk"]["entry_price"]
    assert out["pnl_usd"] == pytest.approx((entry - out["exit_price"]) * 100 * p.contracts
                                           - 0.65 * 2 * 2 * p.contracts, abs=0.01)


def test_stop_loss_when_market_falls():
    p = grader.Position(put_spread_record())
    day = DAY + dt.timedelta(days=1)
    out = p.mark(day, marks(86, sigma=0.35, day=day), 86)
    assert out and out["exit_reason"] == "stop_loss" and out["pnl_usd"] < 0
    assert out["max_adverse_usd"] < 0


def test_time_exit_and_unquoted_days():
    rec = put_spread_record()
    p = grader.Position(rec)
    assert p.mark(DAY + dt.timedelta(days=1), {}, 100) is None   # no quotes: skipped, no guess
    assert p.marks == []
    t_exit = dt.date.fromisoformat(rec["exit_plan"]["time_exit_date"])
    out = p.mark(t_exit, marks(97, day=t_exit), 97)
    assert out and out["exit_reason"] == "time_exit"


def test_expiry_settles_at_intrinsic():
    p = grader.Position(put_spread_record())
    short = next(l for l in p.rec["trade"]["legs"] if l["side"] == "sell")
    out = p.mark(MONTHLY, {}, short["strike"] - 10)              # both puts deep in the money
    assert out["exit_reason"] == "stop_loss"
    assert out["exit_price"] == pytest.approx(5.0)


def test_metrics():
    trades = [{"pnl_usd": 100, "pnl_pct_of_max_loss": 25}, {"pnl_usd": -200, "pnl_pct_of_max_loss": -50}]
    eq = [(1, 25000), (2, 25100), (3, 24900), (4, 25000)]
    m = grader.metrics(trades, eq, 25000)
    assert m["win_rate"] == 0.5 and m["expectancy_pct_of_max_loss"] == -12.5
    assert m["total_pnl_usd"] == -100
    assert m["max_drawdown_pct"] == pytest.approx(100 * 200 / 25100, abs=0.01)


def test_backtest_loop_on_synthetic_days(monkeypatch):
    """Two days: day 1 opens a put credit spread, day 2 the market rallies and
    it takes profit. Uses the real Book, rules and grader."""
    d1, d2 = DAY, DAY + dt.timedelta(days=1)

    def fake_inputs(store, ticker, day):
        if ticker != "SPY":
            return "no data"
        spot = 100.0 if day == d1 else 112.0
        q = chain() if day == d1 else None
        m = marks(spot, day=day)
        if day == d1:
            return (signals(), q, AS_OF, "x", {"a": 1}, m)
        return (signals(spot=spot), [], AS_OF, "x", {}, m)

    monkeypatch.setattr(backtest, "load_inputs", fake_inputs)

    class S:
        def closes_upto(self, t, end):
            return [(d1, 100.0), (d2, 112.0)]

    main, rand = backtest.run(S(), ["SPY"], d1, d2, CFG, 0, "t", log=lambda *a: None)
    assert len(main.closed) == 1 and main.closed[0].outcome["exit_reason"] == "take_profit"
    assert main.equity[-1][1] > 25000
    s = main.summary()
    assert s["all"]["trades"] == 1 and s["by_exit"] == {"take_profit": 1}
