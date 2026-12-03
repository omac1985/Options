"""Daily web page for the paper-trading model. Read-only.

  streamlit run app/app.py

Reads the Supabase database named by DATABASE_URL in .env (the session is
set read-only). Shows what the rules decided today and why, open paper
trades, closed trades and their results, the latest backtest, and data
health. Nothing on this page can place an order or change a record.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from options_model.ingest import load_env  # noqa: E402

load_env(ROOT / ".env")
st.set_page_config(page_title="Options paper model", page_icon="📈", layout="wide")


@st.cache_resource
def conn():
    import psycopg
    c = psycopg.connect(os.environ["DATABASE_URL"], autocommit=True)
    c.execute("set session characteristics as transaction read only")
    return c


@st.cache_data(ttl=300)
def q(sql: str, params: tuple = ()) -> pd.DataFrame:
    with conn().cursor() as cur:
        cur.execute(sql, params)
        cols = [d.name for d in cur.description]
        return pd.DataFrame(cur.fetchall(), columns=cols)


def money(x):
    return "" if x is None or pd.isna(x) else f"${float(x):,.2f}"


st.title("Options paper model")
st.caption("Paper trading only. Rules decide; every number comes from a stored data source. "
           "This is research, not investment advice.")

today_tab, open_tab, hist_tab, bt_tab, health_tab = st.tabs(
    ["Today", "Open trades", "History", "Backtest", "Data health"])

# ------------------------------------------------------------------ Today
with today_tab:
    dec = q("select trade_date, ticker, outcome, reason, rules_fired, rec_id, rules_version "
            "from decisions where trade_date = (select max(trade_date) from decisions) "
            "order by outcome desc, ticker")
    vol = q("select distinct on (ticker) ticker, trade_date, spot, atm_iv_30d, rv_20d, iv_rank "
            "from daily_vol where quote_source = 'thetadata' order by ticker, trade_date desc")
    if dec.empty:
        st.info("No decisions logged yet. The first evening run will fill this in.")
    else:
        day = dec.trade_date.iloc[0]
        n = int((dec.outcome == "trade").sum())
        st.subheader(f"{day}: {n} new paper trade{'s' if n != 1 else ''}")
        st.caption(f"Rules {dec.rules_version.iloc[0]}")
        for _, r in dec.iterrows():
            if r.outcome == "trade":
                rec = q("select record from recommendations where rec_id = %s", (r.rec_id,)).record.iloc[0]
                t, risk = rec["trade"], rec["risk"]
                legs = ", ".join(f"{l['side']} {l['right']} {l['strike']:g}" for l in t["legs"])
                with st.container(border=True):
                    st.markdown(f"**{r.ticker}: {t['strategy'].replace('_', ' ')}**, expiry {t['expiry']}  \n"
                                f"{legs}  \n{risk['kind']} {risk['entry_price']:.2f} x{t['contracts']}, "
                                f"max loss {money(risk['max_loss_usd'])}, max profit {money(risk['max_profit_usd'])}")
                    st.write(rec["why"]["rationale_text"])
                    with st.expander("Every rule that fired"):
                        st.write(r.rules_fired)
            else:
                st.markdown(f"**{r.ticker}**: no trade. {r.reason}")
    if not vol.empty:
        st.subheader("Volatility by ticker")
        v = vol.copy()
        v["IV 30d"] = (v.atm_iv_30d.astype(float) * 100).round(1).astype(str) + "%"
        v["Realised 20d"] = (v.rv_20d.astype(float) * 100).round(1).astype(str) + "%"
        v["IV rank"] = v.iv_rank.astype(float).round(0)
        st.dataframe(v[["ticker", "trade_date", "spot", "IV 30d", "Realised 20d", "IV rank"]],
                     hide_index=True, use_container_width=True)
        st.caption("IV rank: where today's implied volatility sits in its past year, 0 lowest to 100 highest.")

# ------------------------------------------------------------ Open trades
with open_tab:
    op = q("select r.rec_id, r.record from recommendations r left join outcomes o on o.rec_id = r.rec_id "
           "where o.rec_id is null order by r.created_at")
    if op.empty:
        st.info("No open paper trades.")
    for _, r in op.iterrows():
        rec = r.record
        t, risk, ex = rec["trade"], rec["risk"], rec["exit_plan"]
        with st.container(border=True):
            st.markdown(f"**{rec['underlying']['ticker']} {t['strategy'].replace('_', ' ')}** opened "
                        f"{rec['underlying']['price_as_of']}, expiry {t['expiry']}")
            st.write(f"Entry {risk['kind']} {risk['entry_price']:.2f} x{t['contracts']}. "
                     f"Take profit at {ex['take_profit']['value']:.2f}, stop at {ex['stop_loss']['value']:.2f}, "
                     f"close by {ex['time_exit_date']} at the latest. Max loss {money(risk['max_loss_usd'])}.")

# ---------------------------------------------------------------- History
with hist_tab:
    h = q("select o.rec_id, r.record->'underlying'->>'ticker' as ticker, "
          "r.record->'trade'->>'strategy' as strategy, r.record->'underlying'->>'price_as_of' as opened, "
          "o.exit_date, o.exit_reason, o.pnl_usd from outcomes o join recommendations r on r.rec_id = o.rec_id "
          "order by o.exit_date")
    if h.empty:
        st.info("No closed paper trades yet. Trades close on take profit, stop loss or 21 days before expiry.")
    else:
        h["pnl_usd"] = h.pnl_usd.astype(float)
        c1, c2, c3 = st.columns(3)
        c1.metric("Closed trades", len(h))
        c2.metric("Won", f"{(h.pnl_usd > 0).mean():.0%}")
        c3.metric("Total P&L", money(h.pnl_usd.sum()))
        st.line_chart(h.set_index("exit_date").pnl_usd.cumsum(), y_label="Cumulative P&L ($)")
        st.dataframe(h, hide_index=True, use_container_width=True)

# --------------------------------------------------------------- Backtest
with bt_tab:
    bt = q("select backtest_id, created_at, rules_version, params, summary, equity from backtests "
           "order by backtest_id desc limit 1")
    if bt.empty:
        st.info("No backtest stored.")
    else:
        b = bt.iloc[0]
        s = b.summary
        p = b.params
        st.subheader(f"Backtest {p.get('start')} to {p.get('end')}")
        st.caption(f"{b.rules_version}, run {b.created_at:%Y-%m-%d %H:%M} UTC")
        a = s["rules"]["all"]
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Trades", a.get("trades"))
        c2.metric("Won", f"{a.get('win_rate', 0):.0%}")
        c3.metric("Return", f"{a.get('total_return_pct', 0):+.2f}%")
        c4.metric("Max drawdown", f"{a.get('max_drawdown_pct', 0):.1f}%")
        if s.get("random_entry"):
            r = s["random_entry"]
            st.write(f"Random-entry benchmark ({r['runs']} runs): median return "
                     f"{r['median_total_return_pct']:+.2f}%. The rules beat "
                     f"{r['rules_beat_share_of_runs']:.0%} of them.")
        if s.get("spy_buy_and_hold"):
            st.write(f"Holding SPY over the same period: {s['spy_buy_and_hold']['total_return_pct']:+.1f}%.")
        eq = pd.DataFrame(b.equity, columns=["date", "equity"]).set_index("date")
        st.line_chart(eq, y_label="Paper account ($)")
        st.dataframe(pd.DataFrame(s["rules"]["by_strategy"]).T, use_container_width=True)

# ------------------------------------------------------------ Data health
with health_tab:
    st.subheader("Latest runs")
    st.dataframe(q("select run_id, kind, code_version, status, started_at, finished_at, notes "
                   "from runs order by run_id desc limit 15"), hide_index=True, use_container_width=True)
    st.subheader("Volatility history per ticker")
    st.dataframe(q("select ticker, count(*) days, min(trade_date) first_day, max(trade_date) last_day, "
                   "count(*) filter (where atm_iv_30d is null) days_without_iv from daily_vol "
                   "group by ticker order by ticker"), hide_index=True, use_container_width=True)
    st.subheader("Rejected data rows, last 7 days")
    st.dataframe(q("select r.reason, count(*) n from rejected_rows r join runs u on u.run_id = r.run_id "
                   "where u.started_at > now() - interval '7 days' group by r.reason order by n desc"),
                 hide_index=True, use_container_width=True)
