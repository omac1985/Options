"""ThetaData free tier through the local Theta Terminal (v3): end-of-day
option reports. No IV or greeks on the free tier. One request at a time."""

from __future__ import annotations

import datetime as dt

from ..http import get_json
from ..models import OptionQuote, RawResponse
from ..timeutil import NY

TERMINAL = "http://127.0.0.1:25503"
SOURCE = "thetadata"


def fetch_eod(ticker: str, day: dt.date, expiration: str = "*",
              max_dte: int | None = None) -> RawResponse:
    d = day.strftime("%Y%m%d")
    params = {"symbol": ticker, "expiration": expiration,
              "start_date": d, "end_date": d, "format": "json"}
    if max_dte is not None:
        params["max_dte"] = max_dte
    return get_json(SOURCE, TERMINAL, "/v3/option/history/eod", params, {})


def _as_of(row: dict, day: dt.date) -> dt.datetime:
    # 'created' is when ThetaData built the report, in New York time
    # (e.g. '2026-12-01T17:15:06.308'). Fall back to 17:15 ET on the day.
    created = row.get("created")
    if created:
        return dt.datetime.fromisoformat(created[:23]).replace(tzinfo=NY)
    return dt.datetime.combine(day, dt.time(17, 15), tzinfo=NY)


def parse_eod(raw: RawResponse, ticker: str, day: dt.date) -> list[OptionQuote]:
    out = []
    for item in raw.body.get("response") or []:
        c = item["contract"]
        for row in item.get("data") or []:
            out.append(OptionQuote(
                ticker=ticker,
                expiry=dt.date.fromisoformat(c["expiration"]),
                strike=float(c["strike"]),
                option_right=c["right"].lower(),
                as_of=_as_of(row, day),
                bid=row.get("bid"), ask=row.get("ask"),
                iv=None, delta=None, gamma=None, theta=None, vega=None,
                open_interest=None, volume=row.get("volume"),
                source=SOURCE, fetched_at=raw.fetched_at))
    return out
