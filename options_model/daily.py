"""The whole evening run, in order. Meant for Windows Task Scheduler at
about 18:15 New York time each weekday (see scripts/daily.ps1).

  python -m options_model.daily

1. ingest     Alpaca stock bars and option snapshots (record only)
2. volrun     ThetaData end-of-day chain -> today's IV, RV, IV rank
3. engine run the frozen paper-trading rules -> recommendations + decisions
4. engine grade  score open paper trades against today's close

Each step runs even if an earlier one failed, except that the rules never
run on a day whose volatility step failed (the engine fails closed anyway).
Output goes to output/daily/<date>.log.
"""

from __future__ import annotations

import datetime as dt
import subprocess
import sys
from pathlib import Path

from .timeutil import NY

STEPS = [
    ("ingest", ["-m", "options_model.ingest"]),
    ("volrun", ["-m", "options_model.volrun", "daily"]),
    ("engine run", ["-m", "options_model.engine", "run"]),
    ("engine grade", ["-m", "options_model.engine", "grade"]),
]


def main() -> int:
    today = dt.datetime.now(NY).date()
    log = Path("output/daily") / f"{today}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    failed = []
    with log.open("a", encoding="utf-8") as f:
        for name, args in STEPS:
            if name == "engine run" and "volrun" in failed:
                f.write(f"\n=== {name}: skipped, volatility step failed\n")
                failed.append(name)
                continue
            f.write(f"\n=== {name}  {dt.datetime.now(NY):%Y-%m-%d %H:%M:%S} ET\n")
            f.flush()
            rc = subprocess.run([sys.executable, *args], stdout=f, stderr=subprocess.STDOUT).returncode
            f.write(f"=== {name} exit {rc}\n")
            if rc != 0:
                failed.append(name)
        f.write(f"\nDONE {today}: {'all ok' if not failed else 'failed: ' + ', '.join(failed)}\n")
    print(log.read_text(encoding="utf-8")[-3000:])
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
