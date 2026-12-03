"""Step 6 rule options: each is off by default, so rules-1 behaves as before."""

import datetime as dt

from options_model import rules, tune
from tests.test_rules import AS_OF, CFG, chain, signals


def test_premium_only_switches_off_debit_rows():
    cfg = tune.merge(CFG, {"signals": {"premium_only": True}})
    assert rules.choose_strategy(20, 0.15, 0.25, "up", CFG) == "call_debit_spread"
    assert rules.choose_strategy(20, 0.15, 0.25, "up", cfg) is None
    assert rules.choose_strategy(60, 0.25, 0.15, "up", cfg) == "put_credit_spread"


def test_exdiv_schedule_per_ticker():
    start, expiry = dt.date(2026, 10, 7), dt.date(2026, 11, 20)     # no quarterly window
    cfg = tune.merge(CFG, {"events": {"exdiv_schedule": {"TLT": "monthly", "GLD": "none"}}})
    assert rules.exdiv_overlap(start, expiry, cfg, "SPY") is None
    assert rules.exdiv_overlap(start, expiry, cfg, "TLT") == start + dt.timedelta(days=1)
    dec_start, dec_exp = dt.date(2026, 11, 10), dt.date(2026, 12, 18)  # inside Dec window
    assert rules.exdiv_overlap(dec_start, dec_exp, cfg, "GLD") is None
    assert rules.exdiv_overlap(dec_start, dec_exp, cfg, "SPY") == dt.date(2026, 12, 10)


def test_exdiv_block_strategies():
    assert rules.exdiv_blocks("call_debit_spread", CFG)
    cfg = tune.merge(CFG, {"events": {"exdiv_block_strategies": ["call_credit_spread", "iron_condor"]}})
    assert not rules.exdiv_blocks("call_debit_spread", cfg)
    assert rules.exdiv_blocks("iron_condor", cfg)


def test_debit_width_cap():
    sig = signals(iv_rank=10, iv=0.15, rv=0.20, trend="down")
    d = rules.evaluate(sig, chain(sigma=0.15), AS_OF, "x", CFG)
    (_, buy), (_, sell) = d.trade["legs"]
    assert buy.strike - sell.strike > 2
    cfg = tune.merge(CFG, {"strikes": {"debit_max_width": {"SPY": 2}}})
    d = rules.evaluate(sig, chain(sigma=0.15), AS_OF, "x", cfg)
    assert d.trade, d.reason
    (_, buy), (_, sell) = d.trade["legs"]
    assert buy.strike - sell.strike == 2
    assert d.trade["economics"]["width"] == 2


def test_variants_match_plan():
    names = [n for n, _ in tune.VARIANTS]
    assert len(names) == len(set(names)) == 16
    for _, patches in tune.VARIANTS:
        cfg = tune.variant_config(CFG, patches)
        assert set(cfg["strikes"]["width"]) >= set(cfg["universe"])
