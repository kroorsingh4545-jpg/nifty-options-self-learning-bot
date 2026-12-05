"""Study S1 (VWAP + EMA on history): exits, loss rules, gate, calibration matching and a
run on SYNTHETIC sessions (fixtures only; never research evidence)."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import date, time, timedelta

import numpy as np

from research.orb_study.data import BARS, SQUARE_OFF_BAR, Session, bar_index
from research.orb_study.options import Fills, Market, OptTrade, Pricer
from research.orb_study.setups import Entry
from research.shadow.rules import TradeRules
from research.vwap_study.calibrate import candle_end_of_entry, compare, match
from research.vwap_study.exits import BOT, H2_EXITS, H6_EXITS, ExitSpec, simulate
from research.vwap_study.signals import VwapSignal
from research.vwap_study.study import Gate, difference_test, direction_moves, entry_of, gated, loss_stop, run

DAY = date(2024, 3, 5)  # Tuesday; weekly expiry Thursday 2024-03-07


def session(closes: Sequence[float], *, day: date = DAY, vix: float = 14.0) -> Session:
    c = np.full(BARS, np.nan)
    c[:len(closes)] = closes
    o = np.concatenate([[c[0]], c[:-1]])
    return Session(day, o, np.maximum(o, c), np.minimum(o, c), c, np.where(np.isfinite(c), vix, np.nan), vix)


def market() -> Market:
    exp = date(2024, 3, 7)
    return Market(expiry_of=lambda d: exp if d <= exp else None,
                  gap_weights=lambda d, e: [1.0] * max((e - d).days, 0), overnight_share=lambda d: 0.35)


def fills() -> Fills:
    def quote(mid: float) -> tuple[float, float]:
        half = max(0.05, mid * 0.0025)
        return (round(max(0.05, math.floor((mid - half) / 0.05 + 1e-9) * 0.05), 2),
                round(max(math.ceil((mid + half) / 0.05 - 1e-9) * 0.05, 0.10), 2))
    return Fills(quote=quote, charges=lambda side, q, p: 20.0, slippage=0.05, tick=0.05, lot=65)


def bot_rules() -> TradeRules:
    return TradeRules(stop_mode="PREMIUM_PERCENT", stop_value=20, target_mode="R_MULTIPLE", target_value=2.0,
                      trailing_enabled=True, trailing_mode="PREMIUM_PERCENT", trailing_activation=15,
                      trailing_step=5, min_premium=0.0, max_premium=None)


ENTRY_M = bar_index(time(10, 0)) - 1  # the 09:59 bar: signal candle 09:55-09:59 ends 10:00


def entry(direction: int = 1, day: date = DAY, m: int = ENTRY_M, spot: float = 22000.0) -> Entry:
    return Entry("VWAP_EMA", 0, day, m, direction, spot, math.nan, math.nan, math.nan)


def trend(step: float, *, start: float = 22000.0) -> list[float]:
    """Flat to the entry bar, then ``step`` points a minute."""
    return [start] * (ENTRY_M + 1) + [start + step * (k + 1) for k in range(BARS - ENTRY_M - 1)]


def trade(spec: ExitSpec, closes: Sequence[float], direction: int = 1) -> OptTrade:
    s, e = session(closes), entry(direction)
    t = simulate(s, e, Pricer(s, e.m, market()), fills(), bot_rules(), spec)
    assert isinstance(t, OptTrade), t
    return t


def test_strong_trend_hits_the_target_and_the_stop_on_a_fall() -> None:
    assert trade(BOT, trend(3.0)).exit_reason == "TARGET"
    down = trade(BOT, trend(-3.0))
    assert down.exit_reason == "STOP_LOSS" and down.net < 0
    assert trade(BOT, trend(-3.0), direction=-1).exit_reason == "TARGET"  # a put gains on the fall


def test_hold_has_no_target_and_squares_off() -> None:
    t = trade(H2_EXITS[0], trend(0.5))
    assert t.exit_reason == "SQUARE_OFF" and t.exit_m == SQUARE_OFF_BAR


def test_fixed_targets_are_ordered() -> None:
    nets = [trade(spec, trend(3.0)).net for spec in H2_EXITS[1:]]  # 1 R, 2 R, 3 R on a strong trend
    assert nets[0] < nets[1] < nets[2]


def test_time_stop_exits_a_trade_that_is_not_in_profit() -> None:
    t = trade(H6_EXITS[0], [22000.0] * BARS)  # flat: theta makes it a loser at 15 minutes
    assert t.exit_reason == "TIME_STOP" and t.exit_m == ENTRY_M + 15
    assert trade(H6_EXITS[0], trend(3.0)).exit_reason != "TIME_STOP"


def test_half_exit_closes_two_lots_and_reports_per_lot() -> None:
    t = trade(H6_EXITS[2], trend(3.0))
    assert t.info["lots"] == 2 and t.info["exit_reasons"][0] == "TARGET"
    assert t.exit_reason.startswith("TARGET+")
    assert t.net > 0


def test_refusals() -> None:
    s = session(trend(1.0))
    late = entry(m=SQUARE_OFF_BAR)
    assert simulate(s, late, Pricer(s, late.m, market()), fills(), bot_rules(), BOT) == "AFTER_SQUARE_OFF"


def test_entry_and_direction_moves() -> None:
    s = session(trend(1.0))
    sig = VwapSignal(DAY, time(9, 55), time(10, 0), 1, 22000.0, 21990.0, 21995.0, 1.0, 0)
    e = entry_of(sig, s)
    assert e.m == ENTRY_M and e.spot == 22000.0
    assert direction_moves(s, e) == {15: 15.0, 30: 30.0, 60: 60.0}
    assert direction_moves(s, Entry("x", 0, DAY, e.m, -1, 22000.0, 0, 0, 0))[15] == -15.0


def fake(day: date, m: int, exit_m: int, net: float, direction: int = 1) -> tuple[Entry, OptTrade]:
    e = entry(direction, day, m)
    return e, OptTrade("LONG_ATM", day, direction, 2, net, net, 0.0, 100.0, 100.0, 100.0, exit_m, "X",
                       {"r_rupees": 1000.0})


def test_loss_stop_blocks_entries_after_closed_losses_only() -> None:
    rows = [fake(DAY, 40, 50, -100), fake(DAY, 45, 90, -100), fake(DAY, 60, 70, 300), fake(DAY, 100, 120, 50)]
    assert [e.m for e, _ in loss_stop(rows, 1)] == [40, 45]  # the 45 trade was opened before the loss closed
    assert [e.m for e, _ in loss_stop(rows, 2)] == [40, 45, 60]  # two losses closed by 100
    assert len(loss_stop(rows, 99)) == 4


def test_gate_limits_open_trades_cooldown_and_count() -> None:
    rows = [fake(DAY, 40, 200, 10), fake(DAY, 41, 200, 10), fake(DAY, 42, 50, 10)]
    assert [e.m for e, _ in gated(rows, Gate())] == [40, 41]  # max 2 open
    rows = [fake(DAY, 40, 50, -10), fake(DAY, 60, 70, 10), fake(DAY, 70, 80, 10)]
    assert [e.m for e, _ in gated(rows, Gate())] == [40, 70]  # 15-minute cooldown after the loss at bar 50
    rows = [fake(DAY, 40 + 20 * k, 45 + 20 * k, 10) for k in range(6)]
    assert len(gated(rows, Gate())) == 4  # max 4 a day
    rows = [fake(DAY, 40 + 30 * k, 45 + 30 * k, -10) for k in range(5)]
    assert len(gated(rows, Gate())) == 3  # stop after 3 consecutive losses


def test_difference_test_signs() -> None:
    days = [date(y, 3, 5) + timedelta(days=i) for y in (2022, 2023, 2024, 2025) for i in range(20)]
    hi = difference_test(days, [10.0 + (i % 3) for i in range(len(days))], days, [1.0] * len(days))
    assert hi["passed"] and hi["mean"] > 0
    assert not difference_test(days, [1.0] * len(days), days, [5.0] * len(days))["passed"]


def test_calibration_matching_within_five_minutes() -> None:
    a = [(DAY, time(10, 0), 1), (DAY, time(11, 0), -1), (DAY, time(12, 0), 1)]
    b = [(DAY, time(10, 5), 1), (DAY, time(11, 0), 1), (DAY, time(12, 10), 1)]
    pairs, only_a, only_b = match(a, b)
    assert pairs == [((DAY, time(10, 0), 1), (DAY, time(10, 5), 1))]
    assert len(only_a) == 2 and len(only_b) == 2
    assert compare("paper", a, "replay", b)["matched"] == 1


def test_candle_end_of_a_paper_entry() -> None:
    from datetime import datetime
    assert candle_end_of_entry(datetime(2026, 11, 20, 12, 25, 10)) == time(12, 25)
    assert candle_end_of_entry(datetime(2026, 11, 16, 12, 14, 59, 829332)) == time(12, 15)
    assert candle_end_of_entry(datetime(2026, 11, 13, 13, 50, 2, 638649)) == time(13, 50)


def test_run_on_synthetic_sessions_has_every_section() -> None:
    sessions, signals = [], []
    for i, step in enumerate((2.0, -2.0, 0.3, -0.3)):
        d = DAY + timedelta(days=i % 2)
        s = session(trend(step), day=d)
        sessions.append(s)
        signals.append(VwapSignal(d, time(9, 55), time(10, 0), 1 if i % 2 == 0 else -1, 22000.0, 0, 0, 1, 0))
    sessions = sessions[:2]
    rep = run(sessions, signals[:2], mk=market(), fills=fills(), rules=bot_rules(), gate=Gate(),
              is_expiry=lambda d: d.weekday() == 3)
    for k in ("H1_direction", "H1_trade", "H1_gated", "H2", "H3", "H4", "H5", "H6", "tests"):
        assert k in rep
    assert rep["signals"]["total"] == 2 and rep["tests_run"] >= 1
    assert set(rep["H2"]) == {"HOLD", "T1R", "T2R", "T3R"}
    assert set(rep["H6"]) == {"TIME15", "TIME30", "HALF", "TRAIL25", "TRAIL40"}
    assert all("verdict" in t for t in rep["tests"].values())
