from __future__ import annotations

import datetime as dt
import re
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
UTC = dt.timezone.utc


def now_utc() -> dt.datetime:
    return dt.datetime.now(UTC)


def parse_ts(s: str) -> dt.datetime:
    """Parse an RFC 3339 time such as '2026-12-03T20:59:59.987654321Z'.
    Fractions beyond microseconds are cut, not rounded."""
    s = s.replace("Z", "+00:00")
    s = re.sub(r"(\.\d{6})\d+", r"\1", s)
    t = dt.datetime.fromisoformat(s)
    return t if t.tzinfo else t.replace(tzinfo=UTC)
