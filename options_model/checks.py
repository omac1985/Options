"""Data checks. Fail closed: a row that fails any check is rejected, never
repaired or guessed. Thresholds are deliberately simple and live here."""

from __future__ import annotations

import datetime as dt

from .models import OptionQuote, StockBar

MAX_QUOTE_AGE = dt.timedelta(days=4)     # covers a long weekend
IV_RANGE = (0.03, 3.0)                   # 3% to 300%
MAX_SPREAD_FRACTION = 1.0                # ask more than double bid is junk


def check_option(q: OptionQuote, now: dt.datetime) -> str | None:
    """Return a rejection reason, or None if the quote is usable."""
    if q.option_right not in ("call", "put"):
        return f"bad right {q.option_right!r}"
    if q.strike <= 0:
        return "strike not positive"
    if q.expiry < q.as_of.date():
        return "expired before quote time"
    if now - q.as_of > MAX_QUOTE_AGE:
        return f"stale: quote from {q.as_of.isoformat()}"
    if q.as_of > now + dt.timedelta(minutes=5):
        return "quote time in the future"
    if q.bid is None or q.ask is None:
        return "missing bid or ask"
    if q.bid < 0 or q.ask < 0:
        return "negative price"
    if q.ask < q.bid:
        return "ask below bid"
    if q.bid > 0 and (q.ask - q.bid) / q.bid > MAX_SPREAD_FRACTION and q.ask > 0.10:
        return "bid/ask spread too wide"
    if q.iv is not None and not (IV_RANGE[0] <= q.iv <= IV_RANGE[1]):
        return f"IV {q.iv} outside {IV_RANGE}"
    if q.delta is not None:
        if not -1.0 <= q.delta <= 1.0:
            return f"delta {q.delta} outside [-1, 1]"
        if q.option_right == "call" and q.delta < 0:
            return "call with negative delta"
        if q.option_right == "put" and q.delta > 0:
            return "put with positive delta"
    return None


def check_bar(b: StockBar, today: dt.date) -> str | None:
    if min(b.open, b.high, b.low, b.close) <= 0:
        return "non-positive price"
    if not (b.low <= min(b.open, b.close) and max(b.open, b.close) <= b.high):
        return "open/close outside high-low range"
    if b.bar_date > today:
        return "bar dated in the future"
    if b.volume < 0:
        return "negative volume"
    return None
