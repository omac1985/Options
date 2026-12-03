"""Risk-free rate: 3-month US Treasury bill (FRED series DTB3), free, no key.
Values are percent on a discount basis; converted to a continuously
compounded annual rate. Missing days ('.') are skipped, never filled."""

from __future__ import annotations

import csv
import datetime as dt
import io
import math
import urllib.request

from ..timeutil import now_utc

URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DTB3"
SOURCE = "fred:DTB3"


def fetch_csv() -> tuple[str, dt.datetime]:
    fetched_at = now_utc()
    with urllib.request.urlopen(URL, timeout=60) as r:
        return r.read().decode("utf-8"), fetched_at


def parse(text: str) -> dict[dt.date, float]:
    rows = list(csv.reader(io.StringIO(text)))
    out = {}
    for row in rows[1:]:
        if len(row) < 2 or row[1].strip() in ("", "."):
            continue
        out[dt.date.fromisoformat(row[0].strip())] = float(row[1])
    return out


def to_continuous(discount_pct: float, days: int = 91) -> float:
    """Bank-discount T-bill rate to continuous compounding."""
    d = discount_pct / 100.0
    price = 1.0 - d * days / 360.0
    return -math.log(price) * 365.0 / days


def rate_on(rates: dict[dt.date, float], day: dt.date, max_lag_days: int = 7) -> float | None:
    """Latest published rate on or before `day`, at most a week old."""
    for lag in range(max_lag_days + 1):
        v = rates.get(day - dt.timedelta(days=lag))
        if v is not None:
            return to_continuous(v)
    return None
