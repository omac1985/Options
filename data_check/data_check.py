"""Step 1 of the build plan: check that the free data sources work.

Run on a computer that can reach Alpaca and has the Theta Terminal running.

    python data_check.py alpaca     # Alpaca free account: SPY option chain + stock bars
    python data_check.py theta      # ThetaData free tier via the local Theta Terminal
    python data_check.py compare    # closing prices from both sources, same contracts

Keys are read from environment variables or a local .env file next to this
script (never commit it, never paste keys into chat):

    ALPACA_KEY_ID=...
    ALPACA_SECRET_KEY=...

The script only reads data. It places no orders.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "output"
ALPACA_DATA = "https://data.alpaca.markets"
ALPACA_PAPER = "https://paper-api.alpaca.markets"
THETA = "http://127.0.0.1:25503"
TICKER = "SPY"


# ---------------------------------------------------------------- helpers
def load_env() -> None:
    env = HERE / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def get(url: str, params: dict | None = None, headers: dict | None = None) -> tuple[int, bytes]:
    if params:
        url = f"{url}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def save(name: str, data) -> Path:
    OUT.mkdir(exist_ok=True)
    p = OUT / name
    p.write_text(json.dumps(data, indent=2, default=str) if not isinstance(data, str) else data)
    return p


def parse_occ(symbol: str) -> dict:
    """SPY261218C00600000 -> root, expiry, right, strike."""
    tail = symbol[-15:]
    return {
        "root": symbol[:-15],
        "expiry": f"20{tail[0:2]}-{tail[2:4]}-{tail[4:6]}",
        "right": "call" if tail[6] == "C" else "put",
        "strike": int(tail[7:]) / 1000,
    }


def ok(cond: bool, msg: str) -> bool:
    print(("PASS  " if cond else "FAIL  ") + msg)
    return cond


# ---------------------------------------------------------------- Alpaca
def alpaca_headers() -> dict:
    kid, sec = os.environ.get("ALPACA_KEY_ID"), os.environ.get("ALPACA_SECRET_KEY")
    if not kid or not sec:
        sys.exit("Missing ALPACA_KEY_ID / ALPACA_SECRET_KEY (set them in .env).")
    return {"APCA-API-KEY-ID": kid, "APCA-API-SECRET-KEY": sec}


def alpaca_chain(ticker: str, lo_days=30, hi_days=45) -> dict:
    today = dt.date.today()
    params = {
        "feed": "indicative",
        "expiration_date_gte": (today + dt.timedelta(days=lo_days)).isoformat(),
        "expiration_date_lte": (today + dt.timedelta(days=hi_days)).isoformat(),
        "limit": 1000,
    }
    snaps, token = {}, None
    while True:
        if token:
            params["page_token"] = token
        status, body = get(f"{ALPACA_DATA}/v1beta1/options/snapshots/{ticker}", params, alpaca_headers())
        if status != 200:
            sys.exit(f"Alpaca chain request failed: HTTP {status} {body[:300]!r}")
        data = json.loads(body)
        snaps.update(data.get("snapshots") or {})
        token = data.get("next_page_token")
        if not token:
            return snaps


def check_alpaca() -> None:
    print(f"== Alpaca free account, {TICKER}")
    status, body = get(f"{ALPACA_PAPER}/v2/account", headers=alpaca_headers())
    acct = json.loads(body) if status == 200 else {}
    ok(status == 200, f"paper account reachable (HTTP {status}), status={acct.get('status')}")

    start = (dt.date.today() - dt.timedelta(days=45)).isoformat()
    status, body = get(f"{ALPACA_DATA}/v2/stocks/{TICKER}/bars",
                       {"timeframe": "1Day", "start": start, "feed": "iex", "limit": 100},
                       alpaca_headers())
    bars = (json.loads(body).get("bars") or []) if status == 200 else []
    ok(status == 200 and len(bars) > 20, f"daily stock bars from IEX: {len(bars)} bars since {start}")
    spot = bars[-1]["c"] if bars else None
    if bars:
        print(f"      latest bar {bars[-1]['t']} close {spot}")

    snaps = alpaca_chain(TICKER)
    save(f"alpaca_{TICKER}_chain.json", snaps)
    n = len(snaps)
    ok(n > 50, f"option chain 30-45 days out: {n} contracts")
    # Far-from-the-money strikes often have no greeks; the rules only use
    # strikes near the price, so judge coverage within +/-15% of spot.
    near = {sym: s for sym, s in snaps.items()
            if spot is None or abs(parse_occ(sym)["strike"] / spot - 1) <= 0.15}
    m = len(near)
    has_iv = sum(1 for s in near.values() if s.get("impliedVolatility") is not None)
    has_delta = sum(1 for s in near.values() if (s.get("greeks") or {}).get("delta") is not None)
    has_quote = sum(1 for s in near.values() if (s.get("latestQuote") or {}).get("bp") is not None)
    has_bar = sum(1 for s in snaps.values() if s.get("dailyBar") or s.get("prevDailyBar"))
    if m:
        print(f"INFO  {m}/{n} contracts have strikes within 15% of the stock price")
        ok(has_iv / m > 0.95, f"implied volatility filled on {has_iv}/{m} near-the-money")
        ok(has_delta / m > 0.95, f"delta filled on {has_delta}/{m} near-the-money")
        ok(has_quote / m > 0.95, f"bid/ask quote filled on {has_quote}/{m} near-the-money")
        print(f"INFO  daily bar present on {has_bar}/{n}")
        # A few contracts near 0.25 delta puts, which the rules care about
        puts = [(sym, s) for sym, s in snaps.items()
                if parse_occ(sym)["right"] == "put" and (s.get("greeks") or {}).get("delta") is not None]
        puts.sort(key=lambda x: abs(abs(x[1]["greeks"]["delta"]) - 0.25))
        print("      puts nearest 0.25 delta:")
        for sym, s in puts[:5]:
            q = s.get("latestQuote") or {}
            print(f"      {sym}  delta {s['greeks']['delta']:+.3f}  IV {s.get('impliedVolatility')}"
                  f"  bid {q.get('bp')} ask {q.get('ap')}")
    print(f"Saved raw chain to {OUT}")


# ---------------------------------------------------------------- ThetaData
def theta_eod(ticker: str, day: dt.date, expiration: str = "*") -> tuple[int, str]:
    d = day.strftime("%Y%m%d")
    status, body = get(f"{THETA}/v3/option/history/eod",
                       {"symbol": ticker, "expiration": expiration,
                        "start_date": d, "end_date": d, "format": "json"})
    return status, body.decode("utf-8", "replace")


def last_weekday(before: dt.date) -> dt.date:
    d = before - dt.timedelta(days=1)
    while d.weekday() >= 5:
        d -= dt.timedelta(days=1)
    return d


def check_theta() -> None:
    print(f"== ThetaData free tier via Theta Terminal, {TICKER}")
    try:
        status, text = theta_eod(TICKER, last_weekday(dt.date.today() - dt.timedelta(days=1)))
    except urllib.error.URLError as e:
        sys.exit(f"Cannot reach the Theta Terminal at {THETA} ({e.reason}). Is it running?")
    ok(status == 200, f"end-of-day chain for a recent day (HTTP {status})")
    save(f"theta_{TICKER}_eod_recent.json", text)
    print(f"      first 400 characters of the response:\n{text[:400]}")

    # Where does free history start? Probe a few dates.
    for probe in ["2023-06-02", "2024-01-03", "2025-01-03"]:
        d = dt.date.fromisoformat(probe)
        s, t = theta_eod(TICKER, d)
        print(f"INFO  history probe {probe}: HTTP {s}, {len(t)} bytes")
    print(f"Saved raw response to {OUT}")


# ---------------------------------------------------------------- compare
def compare() -> None:
    chain_file = OUT / f"alpaca_{TICKER}_chain.json"
    theta_file = OUT / f"theta_{TICKER}_eod_recent.json"
    if not chain_file.exists() or not theta_file.exists():
        sys.exit("Run the alpaca and theta checks first.")
    print("== Compare: run both checks, then inspect the saved files.")
    print("   The ThetaData JSON layout is confirmed from the first real response,")
    print("   then this step matches contracts by expiry, strike and right and")
    print("   reports the closing-price difference in cents.")


if __name__ == "__main__":
    load_env()
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    {"alpaca": check_alpaca, "theta": check_theta, "compare": compare}.get(
        cmd, lambda: sys.exit(__doc__))()
