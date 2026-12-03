import datetime as dt
import math

import pytest

from options_model import pricing, vol
from options_model.models import OptionQuote
from options_model.sources import rates

UTC = dt.timezone.utc


def test_black_scholes_textbook_value():
    # Hull: S=100, K=100, T=1, r=5%, sigma=20%, no dividend -> call 10.4506.
    S, K, T, r, s = 100.0, 100.0, 1.0, 0.05, 0.20
    F = S * math.exp(r * T)
    assert pricing.price(F, K, T, r, s, "call") == pytest.approx(10.4506, abs=1e-4)
    assert pricing.price(F, K, T, r, s, "put") == pytest.approx(5.5735, abs=1e-4)
    assert pricing.delta(F, K, T, r, s, "call", S) == pytest.approx(0.6368, abs=1e-4)


def test_put_call_parity_holds():
    F, K, T, r, s = 600.0, 580.0, 0.1, 0.04, 0.18
    c, p = pricing.price(F, K, T, r, s, "call"), pricing.price(F, K, T, r, s, "put")
    assert c - p == pytest.approx(math.exp(-r * T) * (F - K), abs=1e-9)


@pytest.mark.parametrize("sigma", [0.08, 0.2, 0.55, 1.5])
@pytest.mark.parametrize("right", ["call", "put"])
def test_implied_vol_round_trip(sigma, right):
    F, K, T, r = 736.0, 710.0, 37 / 365, 0.04
    target = pricing.price(F, K, T, r, sigma, right)
    assert pricing.implied_vol(target, F, K, T, r, right) == pytest.approx(sigma, abs=1e-5)


def test_implied_vol_refuses_impossible_prices():
    F, K, T, r = 100.0, 90.0, 0.1, 0.04
    assert pricing.implied_vol(5.0, F, K, T, r, "call") is None     # below intrinsic
    assert pricing.implied_vol(150.0, F, K, T, r, "call") is None   # above the forward
    assert pricing.implied_vol(None, F, K, T, r, "call") is None


def test_forward_from_parity_uses_median():
    T, r, S = 0.1, 0.04, 100.0
    true_F = 100.3
    good = [(k, pricing.price(true_F, k, T, r, 0.2, "call"),
             pricing.price(true_F, k, T, r, 0.2, "put")) for k in (99.0, 100.0, 101.0)]
    good[0] = (99.0, good[0][1] + 2.0, good[0][2])     # one bad quote
    assert pricing.forward_from_parity(good, T, r, S) == pytest.approx(true_F, abs=1e-6)


def _chain(as_of, expiry, F, r, sigma, strikes):
    T = vol.year_fraction(as_of, expiry)
    out = []
    for k in strikes:
        for right in ("call", "put"):
            m = pricing.price(F, k, T, r, sigma, right)
            out.append(OptionQuote("SPY", expiry, k, right, as_of, m - 0.01, m + 0.01,
                                   None, None, None, None, None, None, None, "test", as_of))
    return out


def test_atm_iv_and_constant_maturity():
    as_of = dt.datetime(2026, 12, 3, 21, 0, tzinfo=UTC)
    r, F = 0.04, 736.0
    e1, e2 = dt.date(2026, 12, 26), dt.date(2027, 1, 15)   # 23 and 43 days
    quotes = (_chain(as_of, e1, F, r, 0.16, range(720, 751, 5))
              + _chain(as_of, e2, F, r, 0.20, range(720, 751, 5)))
    pts = vol.atm_iv_by_expiry(quotes, spot=735.5, r=r, as_of=as_of)
    assert pts[e1]["iv"] == pytest.approx(0.16, abs=2e-3)
    assert pts[e2]["iv"] == pytest.approx(0.20, abs=2e-3)
    iv30 = vol.constant_maturity_iv(pts)
    assert 0.16 < iv30 < 0.20
    assert vol.constant_maturity_iv({e1: pts[e1]}) is None      # not bracketed


def test_realised_vol():
    rets = [0.01 if i % 2 else -0.01 for i in range(24)]      # +-1% alternating
    closes = [100.0]
    for x in rets:
        closes.append(closes[-1] * math.exp(x))
    last = rets[-20:]
    mean = sum(last) / 20
    expected = math.sqrt(sum((x - mean) ** 2 for x in last) / 19 * 252)
    assert vol.realised_vol(closes) == pytest.approx(expected, rel=1e-12)
    assert vol.realised_vol(closes[:10]) is None


def test_iv_rank():
    hist = [0.10 + 0.10 * i / 250 for i in range(251)]           # 0.10 .. 0.20
    assert vol.iv_rank(hist, 0.15) == pytest.approx(50.0, abs=0.5)
    assert vol.iv_rank(hist, 0.25) == 100.0
    assert vol.iv_rank(hist[:50], 0.15) is None                   # too little history


def test_rates_parse_and_convert():
    text = "observation_date,DTB3\n2026-12-01,3.90\n2026-12-02,.\n"
    parsed = rates.parse(text)
    assert parsed == {dt.date(2026, 12, 1): 3.90}
    r = rates.rate_on(parsed, dt.date(2026, 12, 3))
    assert r == pytest.approx(0.0399, abs=5e-4)
    assert rates.rate_on(parsed, dt.date(2026, 12, 20)) is None   # too old
