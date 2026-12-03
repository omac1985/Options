"""Daily volatility measures, from stored data only.

- atm_iv_30d: implied volatility at the money, interpolated to 30 days
- rv_20d: realised volatility from the last 21 daily closes
- iv_rank: where today's atm_iv_30d sits in its own past 252 trading days

Each is computed by fixed rules from rows that carry a source; any input
that is missing makes the measure null rather than guessed.
"""

from __future__ import annotations

import datetime as dt
import math
from collections import defaultdict

from . import pricing
from .models import OptionQuote

TARGET_DAYS = 30
MIN_DAYS, MAX_DAYS = 7, 90
IV_RANK_WINDOW = 252
IV_RANK_MIN_OBS = 200
YEAR_DAYS = 365.0
METHOD_VERSION = "vol-1"


def year_fraction(as_of: dt.datetime, expiry: dt.date) -> float:
    # Options stop trading at 16:00 New York time on expiry day; treat
    # expiry as 21:00 UTC (16:00 ET in winter, within an hour otherwise).
    exp = dt.datetime.combine(expiry, dt.time(21, 0), tzinfo=dt.timezone.utc)
    return max((exp - as_of).total_seconds(), 0.0) / (YEAR_DAYS * 86400)


def atm_iv_by_expiry(quotes: list[OptionQuote], spot: float, r: float,
                     as_of: dt.datetime) -> dict[dt.date, dict]:
    """For each expiry: forward from parity, then the average of call and put
    IV at the strike nearest the forward."""
    by_exp: dict[dt.date, dict[float, dict[str, float]]] = defaultdict(lambda: defaultdict(dict))
    for q in quotes:
        if q.mid is not None:
            by_exp[q.expiry][q.strike][q.option_right] = q.mid
    out = {}
    for expiry, strikes in by_exp.items():
        T = year_fraction(as_of, expiry)
        days = T * YEAR_DAYS
        if not (MIN_DAYS <= days <= MAX_DAYS):
            continue
        pairs = [(k, v.get("call"), v.get("put")) for k, v in strikes.items()]
        F = pricing.forward_from_parity(pairs, T, r, spot)
        if F is None:
            continue
        k_atm = min((k for k, c, p in pairs if c and p), key=lambda k: abs(k - F))
        ivs = [pricing.implied_vol(strikes[k_atm][side], F, k_atm, T, r, side)
               for side in ("call", "put")]
        ivs = [v for v in ivs if v is not None]
        if ivs:
            out[expiry] = {"T": T, "forward": F, "strike": k_atm, "iv": sum(ivs) / len(ivs)}
    return out


def constant_maturity_iv(points: dict[dt.date, dict], days: int = TARGET_DAYS) -> float | None:
    """Interpolate total variance (iv^2 * T) linearly in T between the two
    expiries either side of `days`. No extrapolation: null if not bracketed."""
    t = days / YEAR_DAYS
    pts = sorted((p["T"], p["iv"]) for p in points.values())
    below = [p for p in pts if p[0] <= t]
    above = [p for p in pts if p[0] >= t]
    if not below or not above:
        return None
    (t1, v1), (t2, v2) = below[-1], above[0]
    if t2 == t1:
        return v1
    w1, w2 = v1 * v1 * t1, v2 * v2 * t2
    w = w1 + (w2 - w1) * (t - t1) / (t2 - t1)
    return math.sqrt(w / t) if w > 0 else None


def realised_vol(closes: list[float], window: int = 20) -> float | None:
    """Annualised close-to-close volatility of the last `window` daily log
    returns. `closes` is oldest first."""
    if len(closes) < window + 1:
        return None
    c = closes[-(window + 1):]
    rets = [math.log(b / a) for a, b in zip(c, c[1:])]
    mean = sum(rets) / len(rets)
    var = sum((x - mean) ** 2 for x in rets) / (len(rets) - 1)
    return math.sqrt(var * 252)


def iv_rank(history: list[float], today: float) -> float | None:
    """0 to 100. `history` is past daily values, oldest first, not including
    today. Null until there are IV_RANK_MIN_OBS observations."""
    window = history[-(IV_RANK_WINDOW - 1):] + [today]
    if len(window) < IV_RANK_MIN_OBS:
        return None
    lo, hi = min(window), max(window)
    return 50.0 if hi == lo else 100.0 * (today - lo) / (hi - lo)
