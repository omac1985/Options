"""Tests for parsing and data checks. Fixtures copy the response shapes seen
in the step 1 runs; the numbers are made up for testing."""

import datetime as dt

from options_model.checks import check_bar, check_option
from options_model.models import OptionQuote, RawResponse, StockBar
from options_model.sources import alpaca, thetadata
from options_model.timeutil import NY, UTC, parse_ts

NOW = dt.datetime(2026, 12, 3, 22, 0, tzinfo=UTC)

ALPACA_CHAIN = RawResponse("alpaca", "/v1beta1/options/snapshots/SPY?x", NOW, 200, {
    "snapshots": {
        "SPY270108P00710000": {
            "latestQuote": {"t": "2026-12-03T20:59:59.987654321Z", "bp": 6.98, "ap": 7.06},
            "greeks": {"delta": -0.25, "gamma": 0.01, "theta": -0.12, "vega": 0.8},
            "impliedVolatility": 0.1978,
            "dailyBar": {"v": 1200},
        },
        "SPY270108C01250000": {   # far strike: Alpaca leaves greeks empty
            "latestQuote": {"t": "2026-12-03T20:59:00Z", "bp": 0.0, "ap": 0.01},
        },
    },
    "next_page_token": None,
})

THETA_EOD = RawResponse("thetadata", "/v3/option/history/eod?x", NOW, 200, {
    "response": [{
        "contract": {"right": "CALL", "expiration": "2027-04-30", "symbol": "SPY", "strike": 701.000},
        "data": [{"created": "2026-12-01T17:15:06.308", "bid": 63.32, "ask": 66.96,
                  "close": 0.00, "open": 0.00, "high": 0.00, "low": 0.00, "volume": 0}],
    }],
})


def quote(**kw):
    base = dict(ticker="SPY", expiry=dt.date(2027, 1, 8), strike=710.0, option_right="put",
                as_of=NOW - dt.timedelta(hours=1), bid=6.98, ask=7.06, iv=0.2, delta=-0.25,
                gamma=None, theta=None, vega=None, open_interest=None, volume=None,
                source="alpaca", fetched_at=NOW)
    base.update(kw)
    return OptionQuote(**base)


def test_parse_occ():
    assert alpaca.parse_occ("SPY270108P00710000") == ("SPY", dt.date(2027, 1, 8), "put", 710.0)
    assert alpaca.parse_occ("SPY261218C00600500")[3] == 600.5


def test_parse_ts_nanoseconds_and_z():
    t = parse_ts("2026-12-03T20:59:59.987654321Z")
    assert t == dt.datetime(2026, 12, 3, 20, 59, 59, 987654, tzinfo=UTC)


def test_alpaca_chain_parse_keeps_source_and_time():
    qs = {q.strike: q for q in alpaca.parse_chain(ALPACA_CHAIN, "SPY")}
    put = qs[710.0]
    assert (put.bid, put.ask, put.mid, put.delta, put.iv) == (6.98, 7.06, 7.02, -0.25, 0.1978)
    assert put.source == "alpaca" and put.fetched_at == NOW
    assert put.as_of.tzinfo is not None
    far = qs[1250.0]
    assert far.delta is None and far.iv is None and far.mid is None   # bid 0: no midpoint


def test_theta_parse_uses_mid_not_zero_close():
    (q,) = thetadata.parse_eod(THETA_EOD, "SPY", dt.date(2026, 12, 1))
    assert q.option_right == "call" and q.strike == 701.0
    assert q.mid == 65.14
    assert q.as_of == dt.datetime(2026, 12, 1, 17, 15, 6, 308000, tzinfo=NY)
    assert q.iv is None   # free tier has no IV


def test_good_quote_passes():
    assert check_option(quote(), NOW) is None


def test_checks_reject_bad_data():
    cases = {
        "stale": quote(as_of=NOW - dt.timedelta(days=10)),
        "future": quote(as_of=NOW + dt.timedelta(hours=1)),
        "missing": quote(bid=None),
        "ask below bid": quote(bid=7.5, ask=7.0),
        "IV": quote(iv=5.0),
        "put with positive delta": quote(delta=0.3),
        "expired": quote(expiry=dt.date(2026, 11, 20)),
        "spread": quote(bid=1.0, ask=3.0),
    }
    for name, q in cases.items():
        assert check_option(q, NOW) is not None, name


def test_bar_checks():
    ok = StockBar("SPY", dt.date(2026, 12, 3), 730, 738, 729, 736.12, 1000, "alpaca", "iex", NOW)
    assert check_bar(ok, dt.date(2026, 12, 3)) is None
    bad = StockBar("SPY", dt.date(2026, 12, 3), 730, 735, 729, 736.12, 1000, "alpaca", "iex", NOW)
    assert check_bar(bad, dt.date(2026, 12, 3)) is not None


def test_same_input_same_output():
    a = [q.as_dict() for q in alpaca.parse_chain(ALPACA_CHAIN, "SPY")]
    b = [q.as_dict() for q in alpaca.parse_chain(ALPACA_CHAIN, "SPY")]
    assert a == b
