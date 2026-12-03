"""Alpaca free account (Basic plan): option chain snapshots on the indicative
feed, and daily stock bars from IEX. Read-only."""

from __future__ import annotations

import datetime as dt
import os

from ..http import get_json
from ..models import OptionQuote, RawResponse, StockBar
from ..timeutil import parse_ts

DATA = "https://data.alpaca.markets"
SOURCE = "alpaca"


def _headers() -> dict:
    kid, sec = os.environ.get("ALPACA_KEY_ID"), os.environ.get("ALPACA_SECRET_KEY")
    if not kid or not sec:
        raise RuntimeError("ALPACA_KEY_ID / ALPACA_SECRET_KEY are not set")
    return {"APCA-API-KEY-ID": kid, "APCA-API-SECRET-KEY": sec}


def parse_occ(symbol: str) -> tuple[str, dt.date, str, float]:
    """'SPY270108P00710000' -> ('SPY', 2027-01-08, 'put', 710.0)."""
    tail = symbol[-15:]
    expiry = dt.date(2000 + int(tail[0:2]), int(tail[2:4]), int(tail[4:6]))
    right = {"C": "call", "P": "put"}[tail[6]]
    return symbol[:-15], expiry, right, int(tail[7:]) / 1000


def fetch_chain(ticker: str, exp_from: dt.date, exp_to: dt.date) -> list[RawResponse]:
    """All pages of the chain for expiries in [exp_from, exp_to]."""
    params = {"feed": "indicative", "limit": 1000,
              "expiration_date_gte": exp_from.isoformat(),
              "expiration_date_lte": exp_to.isoformat()}
    pages, token = [], None
    while True:
        if token:
            params["page_token"] = token
        raw = get_json(SOURCE, DATA, f"/v1beta1/options/snapshots/{ticker}", params, _headers())
        pages.append(raw)
        token = raw.body.get("next_page_token") if raw.http_status == 200 else None
        if not token:
            return pages


def parse_chain(raw: RawResponse, ticker: str) -> list[OptionQuote]:
    out = []
    for symbol, s in (raw.body.get("snapshots") or {}).items():
        root, expiry, right, strike = parse_occ(symbol)
        q = s.get("latestQuote") or {}
        g = s.get("greeks") or {}
        daily = s.get("dailyBar") or {}
        as_of = parse_ts(q["t"]) if q.get("t") else raw.fetched_at
        out.append(OptionQuote(
            ticker=ticker, expiry=expiry, strike=strike, option_right=right,
            as_of=as_of, bid=q.get("bp"), ask=q.get("ap"),
            iv=s.get("impliedVolatility"), delta=g.get("delta"), gamma=g.get("gamma"),
            theta=g.get("theta"), vega=g.get("vega"),
            open_interest=None, volume=daily.get("v"),
            source=SOURCE, fetched_at=raw.fetched_at))
    return out


def fetch_bars(ticker: str, start: dt.date) -> RawResponse:
    return get_json(SOURCE, DATA, f"/v2/stocks/{ticker}/bars",
                    {"timeframe": "1Day", "start": start.isoformat(),
                     "feed": "iex", "limit": 10000, "adjustment": "raw"}, _headers())


def parse_bars(raw: RawResponse, ticker: str) -> list[StockBar]:
    return [StockBar(ticker=ticker, bar_date=parse_ts(b["t"]).date(),
                     open=b["o"], high=b["h"], low=b["l"], close=b["c"], volume=b["v"],
                     source=SOURCE, feed="iex", fetched_at=raw.fetched_at)
            for b in raw.body.get("bars") or []]
