"""Grading (step 5). Pure functions: a logged trade plus later end-of-day
quotes in, an outcome out. The live grader and the backtest both use this
code, so paper results and backtest results are scored the same way.

Each trading day after entry, at the close:
  1. value the spread from the legs' bid/ask midpoints;
  2. if the take-profit or stop-loss level from the record's exit plan is
     reached, close; else if the day is on or after the time-exit date, close;
  3. the exit price is the value worsened by the same 25% of the combined
     bid-ask used at entry; commission is charged per contract per leg on
     entry and exit.
A day with any leg unquoted is skipped (no guess). Past expiry the legs
settle at intrinsic value from the stock close.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

COMMISSION_PER_CONTRACT = 0.65


def leg_quote(quotes: dict, expiry: dt.date, right: str, strike: float):
    q = quotes.get((expiry, right, float(strike)))
    if q is None:
        return None
    bid, ask = q
    if bid is None or ask is None or ask <= 0 or bid < 0 or ask < bid:
        return None
    return bid, ask


@dataclass
class Position:
    rec: dict                      # the logged record (rules.make_record shape)
    marks: list = field(default_factory=list)   # (date, value, pnl_usd)
    outcome: dict | None = None

    @property
    def ticker(self) -> str:
        return self.rec["underlying"]["ticker"]

    @property
    def entry_date(self) -> dt.date:
        return dt.date.fromisoformat(self.rec["underlying"]["price_as_of"])

    @property
    def expiry(self) -> dt.date:
        return dt.date.fromisoformat(self.rec["trade"]["expiry"])

    @property
    def contracts(self) -> int:
        return self.rec["trade"]["contracts"]

    @property
    def kind(self) -> str:
        return self.rec["risk"]["kind"]

    def commission(self) -> float:
        return COMMISSION_PER_CONTRACT * len(self.rec["trade"]["legs"]) * self.contracts * 2

    def value(self, quotes: dict, spot: float | None, day: dt.date):
        """(value, combined bid-ask) per share, signed so that for a credit
        trade it is the cost to buy back and for a debit trade the worth.
        None if any leg is unquoted."""
        total, spread = 0.0, 0.0
        for leg in self.rec["trade"]["legs"]:
            sign = 1 if leg["side"] == "sell" else -1
            if self.kind == "debit":
                sign = -sign
            if day >= self.expiry:
                if spot is None:
                    return None
                k = leg["strike"]
                mid = max(spot - k, 0.0) if leg["right"] == "call" else max(k - spot, 0.0)
                ba = 0.0
            else:
                q = leg_quote(quotes, self.expiry, leg["right"], leg["strike"])
                if q is None:
                    return None
                mid, ba = (q[0] + q[1]) / 2, q[1] - q[0]
            total += sign * mid
            spread += ba
        return total, spread

    def pnl_per_share(self, exit_price: float) -> float:
        entry = self.rec["risk"]["entry_price"]
        return entry - exit_price if self.kind == "credit" else exit_price - entry

    def mark(self, day: dt.date, quotes: dict, spot: float | None, penalty: float = 0.25):
        """Check the exit rules at this day's close. Returns the outcome dict
        when the trade closes, else None."""
        if self.outcome is not None or day <= self.entry_date:
            return None
        got = self.value(quotes, spot, day)
        if got is None:
            return None
        val, ba = got
        pnl_mid = self.pnl_per_share(val) * 100 * self.contracts
        self.marks.append((day, round(val, 4), round(pnl_mid, 2)))
        plan = self.rec["exit_plan"]
        tp, sl = plan["take_profit"]["value"], plan["stop_loss"]["value"]
        if self.kind == "credit":
            hit_tp, hit_sl = val <= tp, val >= sl
        else:
            hit_tp, hit_sl = val >= tp, val <= sl
        time_exit = dt.date.fromisoformat(plan["time_exit_date"])
        reason = ("stop_loss" if hit_sl else "take_profit" if hit_tp else
                  "expired" if day >= self.expiry else
                  "time_exit" if day >= time_exit else None)
        if reason is None:
            return None
        exit_price = val + penalty * ba if self.kind == "credit" else val - penalty * ba
        exit_price = max(exit_price, 0.0)
        pnl = self.pnl_per_share(exit_price) * 100 * self.contracts - self.commission()
        max_loss_usd = self.rec["risk"]["max_loss_usd"]
        self.outcome = {
            "exit_date": day.isoformat(), "exit_reason": reason,
            "exit_price": round(exit_price, 4), "pnl_usd": round(pnl, 2),
            "pnl_pct_of_max_loss": round(100 * pnl / max_loss_usd, 2),
            "max_adverse_usd": round(min([m[2] for m in self.marks] + [0.0]), 2),
            "days_held": (day - self.entry_date).days,
            "commission_usd": round(self.commission(), 2),
            "exit_rule": f"value {val:.4f} at the close; exit price worsened by "
                         f"{penalty:.0%} of the combined bid-ask {ba:.4f}",
        }
        return self.outcome

    def unrealised_usd(self) -> float:
        return self.marks[-1][2] if self.marks else 0.0


# ------------------------------------------------------------------ metrics

def metrics(trades: list[dict], equity: list[tuple], account: float) -> dict:
    """trades: outcomes with strategy and max_loss_usd; equity: [(date, value)]."""
    import math
    import statistics
    n = len(trades)
    out = {"trades": n}
    if n == 0:
        return out
    pnls = [t["pnl_usd"] for t in trades]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    out.update({
        "win_rate": round(len(wins) / n, 4),
        "avg_win_usd": round(statistics.mean(wins), 2) if wins else None,
        "avg_loss_usd": round(statistics.mean(losses), 2) if losses else None,
        "expectancy_pct_of_max_loss": round(statistics.mean(t["pnl_pct_of_max_loss"] for t in trades), 2),
        "total_pnl_usd": round(sum(pnls), 2),
        "total_return_pct": round(100 * sum(pnls) / account, 2),
    })
    if len(equity) > 1:
        peak, mdd = equity[0][1], 0.0
        for _, v in equity:
            peak = max(peak, v)
            mdd = max(mdd, (peak - v) / peak)
        rets = [b[1] / a[1] - 1 for a, b in zip(equity, equity[1:])]
        sd = statistics.pstdev(rets)
        out["max_drawdown_pct"] = round(100 * mdd, 2)
        out["sharpe"] = round(statistics.mean(rets) / sd * math.sqrt(252), 2) if sd > 0 else None
    return out
