"""Black-76 option maths on the forward price. Pure functions, no I/O.

Using the forward (found from put-call parity) means no dividend guess is
needed. These are European formulas; the listed ETF options are American,
so very deep in-the-money puts can be slightly mispriced. The model only
uses strikes near the money, where the difference is small.
"""

from __future__ import annotations

import math

SQRT2 = math.sqrt(2.0)
IV_LOW, IV_HIGH = 0.001, 5.0


def norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / SQRT2))


def _d1_d2(F: float, K: float, T: float, sigma: float) -> tuple[float, float]:
    sd = sigma * math.sqrt(T)
    d1 = (math.log(F / K) + 0.5 * sd * sd) / sd
    return d1, d1 - sd


def price(F: float, K: float, T: float, r: float, sigma: float, right: str) -> float:
    df = math.exp(-r * T)
    d1, d2 = _d1_d2(F, K, T, sigma)
    if right == "call":
        return df * (F * norm_cdf(d1) - K * norm_cdf(d2))
    return df * (K * norm_cdf(-d2) - F * norm_cdf(-d1))


def delta(F: float, K: float, T: float, r: float, sigma: float, right: str,
          spot: float) -> float:
    """Delta with respect to the spot price. With F = S e^((r-q)T) this is
    e^(-qT) N(d1) for a call, written here as df * N(d1) * F / S."""
    df = math.exp(-r * T)
    d1, _ = _d1_d2(F, K, T, sigma)
    n = norm_cdf(d1) if right == "call" else norm_cdf(d1) - 1.0
    return df * n * F / spot


def implied_vol(target: float, F: float, K: float, T: float, r: float, right: str,
                tol: float = 1e-7, max_iter: int = 200) -> float | None:
    """Bisection. Returns None when the price is outside no-arbitrage bounds
    or no volatility in [IV_LOW, IV_HIGH] reproduces it: fail closed."""
    if target is None or T <= 0 or F <= 0 or K <= 0:
        return None
    df = math.exp(-r * T)
    intrinsic = df * max(F - K, 0.0) if right == "call" else df * max(K - F, 0.0)
    upper = df * F if right == "call" else df * K
    if not (intrinsic < target < upper):
        return None
    lo, hi = IV_LOW, IV_HIGH
    if not (price(F, K, T, r, lo, right) <= target <= price(F, K, T, r, hi, right)):
        return None
    for _ in range(max_iter):
        mid = 0.5 * (lo + hi)
        if price(F, K, T, r, mid, right) < target:
            lo = mid
        else:
            hi = mid
        if hi - lo < tol:
            break
    return 0.5 * (lo + hi)


def forward_from_parity(pairs: list[tuple[float, float, float]], T: float, r: float,
                        spot: float) -> float | None:
    """pairs = [(strike, call_mid, put_mid)]. Uses the three strikes nearest
    the spot price and takes the median, so one bad quote cannot move it.
    F = K + e^(rT) (C - P)."""
    usable = sorted((p for p in pairs if p[1] and p[2]), key=lambda p: abs(p[0] - spot))[:3]
    if not usable:
        return None
    fs = sorted(k + math.exp(r * T) * (c - p) for k, c, p in usable)
    return fs[len(fs) // 2]
