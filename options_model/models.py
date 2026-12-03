"""Plain data records. Every market value carries where and when it came from."""

from __future__ import annotations

import datetime as dt
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class RawResponse:
    source: str            # 'alpaca' | 'thetadata'
    endpoint: str          # path + query string, never credentials
    fetched_at: dt.datetime
    http_status: int
    body: object           # parsed JSON


@dataclass(frozen=True)
class StockBar:
    ticker: str
    bar_date: dt.date
    open: float
    high: float
    low: float
    close: float
    volume: int
    source: str
    feed: str
    fetched_at: dt.datetime


@dataclass(frozen=True)
class OptionQuote:
    ticker: str
    expiry: dt.date
    strike: float
    option_right: str      # 'call' | 'put'
    as_of: dt.datetime
    bid: float | None
    ask: float | None
    iv: float | None
    delta: float | None
    gamma: float | None
    theta: float | None
    vega: float | None
    open_interest: int | None
    volume: int | None
    source: str
    fetched_at: dt.datetime

    @property
    def mid(self) -> float | None:
        """Bid/ask midpoint. Used instead of 'close', which is 0 on days a
        contract did not trade (seen in ThetaData end-of-day rows)."""
        if self.bid is None or self.ask is None or self.bid <= 0 or self.ask <= 0:
            return None
        return round((self.bid + self.ask) / 2, 4)

    def as_dict(self) -> dict:
        d = asdict(self)
        d["mid"] = self.mid
        return d
