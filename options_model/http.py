"""The only place that talks to the network. Every call returns a
RawResponse stamped with source, endpoint and fetch time."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request

from .models import RawResponse
from .timeutil import now_utc


def get_json(source: str, base: str, path: str, params: dict, headers: dict,
             retries: int = 3) -> RawResponse:
    endpoint = f"{path}?{urllib.parse.urlencode(params)}" if params else path
    for attempt in range(retries):
        fetched_at = now_utc()
        req = urllib.request.Request(base + endpoint, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return RawResponse(source, endpoint, fetched_at, r.status, json.loads(r.read()))
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                time.sleep(2 ** attempt * 5)
                continue
            body = e.read().decode("utf-8", "replace")[:2000]
            return RawResponse(source, endpoint, fetched_at, e.code, {"error": body})
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            # Network trouble (timeout, DNS, dropped connection): retry, and if it
            # persists return status 0 so the caller records a FAIL and carries on
            # instead of the whole run crashing.
            if attempt < retries - 1:
                time.sleep(2 ** attempt * 5)
                continue
            return RawResponse(source, endpoint, fetched_at, 0,
                               {"error": f"network: {type(e).__name__}: {e}"[:2000]})
    raise AssertionError("unreachable")
