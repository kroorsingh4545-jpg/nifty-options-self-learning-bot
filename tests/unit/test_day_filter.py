"""Study S7 (no-trade day filter): conditions, filter mechanics, selection, test verdicts, false breakouts, gate."""

from __future__ import annotations

import math
from datetime import date, time

import numpy as np
import pytest

from research.day_filter.conditions import (
    DayFeatures,
    day_features,
    expected_move,
    known_at,
    tercile_bucket,
    tercile_cuts,
)
from research.day_filter.false_breakouts import Breakout, back_inside, history_report
from research.day_filter.gate import ALLOW, SKIP, FilterSpec, decide
from research.day_filter.study import Candidate, TradeRow, choose, evaluate, evaluate_on_test, removed
from research.orb_study.data import bar_start, make_session
from research.regime.samples import SampleSettings

D = date(2025, 3, 3)


def _session(day: date = D, start: float = 100.0, step: float = 0.1) -> object:
    bars = {}
    for m in range(375):
        p = start + step * m
        bars[bar_start(m)] = (p, p + 0.05, p - 0.05, p)
    vix = {bar_start(m): 15.0 + (0.5 if m >= 10 else 0.0) for m in range(375)}
    return make_session(day, bars, vix, 14.0)


def test_expected_move_uses_previous_close_and_vix() -> None:
    em = expected_move(25000.0, 16.0)
    assert em == pytest.approx(25000 * 0.16 / math.sqrt(252))
    assert expected_move(None, 16.0) is None and expected_move(25000.0, 0.0) is None


def test_day_features_are_relative_to_the_expected_move() -> None:
    s = _session()
    f = day_features(s, 99.0, 14.0, is_expiry=True, settings=SampleSettings())  # type: ignore[arg-type]
    em = expected_move(99.0, 14.0)
    assert em is not None and f.em == pytest.approx(em)
    assert f.gap_ratio == pytest.approx(1.0 / em)
    assert f.or_width_ratio == pytest.approx((100 + 0.1 * 14 + 0.05 - (100 - 0.05)) / em)
    assert f.er30 == pytest.approx(1.0)  # a straight line is perfectly efficient
    assert f.vix_change == pytest.approx(15.5 / 14.0 - 1)  # VIX at the 09:29 bar (the step came at 09:25)
    assert f.is_expiry and f.pulse_features


def test_missing_inputs_make_a_condition_unknown() -> None:
    s = _session()
    s.c[3] = np.nan  # type: ignore[attr-defined]
    f = day_features(s, None, None, is_expiry=False, settings=SampleSettings())  # type: ignore[arg-type]
    assert f.em is None and f.gap_ratio is None and f.or_width_ratio is None and f.er30 is None
    assert f.vix_change is None


def test_tercile_cuts_and_buckets() -> None:
    cuts = tercile_cuts([float(x) for x in range(1, 10)])
    labels = ("LOW", "MID", "HIGH")
    assert tercile_bucket(1.0, cuts, labels) == "LOW"
    assert tercile_bucket(5.0, cuts, labels) == "MID"
    assert tercile_bucket(9.0, cuts, labels) == "HIGH"
    assert tercile_bucket(None, cuts, labels) is None and tercile_bucket(math.nan, cuts, labels) is None


def test_known_at_times() -> None:
    assert known_at("C1_GAP") == 9 * 60 + 16 and known_at("C3_ER30") == 9 * 60 + 45
    assert known_at("C5_EXPIRY") == 9 * 60 + 15


def _row(day: date, end: time, net: float, strategy: str = "ORB") -> TradeRow:
    return TradeRow(strategy, day, end.hour * 60 + end.minute, net)


def test_a_filter_only_removes_its_strategy_on_its_bucket_from_the_known_at_time() -> None:
    c = Candidate("ORB", "C3_ER30", "CHOP")
    days = {D: {"C3_ER30": "CHOP"}, date(2025, 3, 4): {"C3_ER30": "TREND"}, date(2025, 3, 5): {"C3_ER30": None}}
    assert removed(_row(D, time(9, 50), -1), c, days)
    assert not removed(_row(D, time(9, 40), -1), c, days)  # before 09:45: the condition was not known yet
    assert not removed(_row(D, time(9, 50), -1, "VWAP_EMA"), c, days)
    assert not removed(_row(date(2025, 3, 4), time(9, 50), -1), c, days)
    assert not removed(_row(date(2025, 3, 5), time(9, 50), -1), c, days)  # UNKNOWN never skips


def _train_rows() -> tuple[list[TradeRow], dict[date, dict[str, str | None]]]:
    """Each training year: 6 'bad' days (CHOP, -300 a trade) and 12 others (+100 / -100 alternating)."""
    rows, days = [], {}
    for y in (2022, 2023, 2024):
        for k in range(18):
            d = date(y, 1 + k // 2, 1 + 14 * (k % 2) + 1)
            bad = k < 6
            days[d] = {"C3_ER30": "CHOP" if bad else "TREND"}
            for j in range(3):
                rows.append(_row(d, time(10, 0), -300.0 if bad else (100.0 if j % 2 == 0 else -100.0)))
    return rows, days


def test_selection_picks_the_selective_bucket_and_never_the_test_years() -> None:
    rows, days = _train_rows()
    rows.append(_row(date(2025, 6, 2), time(10, 0), -1e9))  # a test-year trade must not influence the choice
    chosen, screened = choose(rows, days)
    assert chosen["ORB"] == Candidate("ORB", "C3_ER30", "CHOP")
    assert chosen["VWAP_EMA"] is None
    assert len(screened) == 36
    ev = evaluate(rows, Candidate("ORB", "C3_ER30", "CHOP"), days, (2022, 2023, 2024))
    assert ev["n_all"] == 162 and ev["n_removed"] == 54 and ev["selectivity"] > 0


def test_a_filter_that_removes_more_than_half_is_not_eligible() -> None:
    rows, days = _train_rows()
    flipped = {d: {"C3_ER30": "TREND" if v["C3_ER30"] == "CHOP" else "CHOP"} for d, v in days.items()}
    chosen, screened = choose(rows, flipped)
    x = next(s for s in screened if s["candidate"] == Candidate("ORB", "C3_ER30", "CHOP").name)
    assert not x["eligible"] and "removes more than half the trades" in x["why_not"]


def _test_rows(bad: float, other: float) -> tuple[list[TradeRow], dict[date, dict[str, str | None]]]:
    rows, days = [], {}
    for y in (2025, 2026):
        for k in range(40):
            d = date(y, 1 + k // 4, 1 + 7 * (k % 4))
            is_bad = k % 4 == 0
            days[d] = {"C3_ER30": "CHOP" if is_bad else "TREND"}
            rows.append(_row(d, time(10, 0), (bad if is_bad else other) + (k % 3 - 1)))
    return rows, days


def _noisy_rows(bad: float, other: float, noise: float) -> tuple[list[TradeRow], dict[date, dict[str, str | None]]]:
    """Day-level noise, 4 trades a day (two +50, two -50 around the day's level)."""
    rows, days = [], {}
    for y in (2025, 2026):
        for k in range(40):
            d = date(y, 1 + k // 4, 1 + 7 * (k % 4))
            is_bad = k % 4 == 0
            days[d] = {"C3_ER30": "CHOP" if is_bad else "TREND"}
            e = noise * (((k * 37 + y) % 7) - 3) / 3
            for j in range(4):
                rows.append(_row(d, time(10, 0), (bad if is_bad else other) + e + (50.0 if j % 2 else -50.0)))
    return rows, days


def test_the_owner_pass_rule_and_the_selectivity_label() -> None:
    c = Candidate("ORB", "C3_ER30", "CHOP")
    rows, days = _test_rows(bad=-500.0, other=50.0)
    t = evaluate_on_test(rows, c, days, n_tested=2)
    assert t["passed_owner_rule"] and t["selective"] and t["verdict"] == "PASS"
    # skipped days are no worse than the rest (a losing strategy): the total improves, but not selectively
    rows, days = _noisy_rows(bad=-105.0, other=-100.0, noise=150.0)
    t = evaluate_on_test(rows, c, days, n_tested=2)
    assert t["passed_owner_rule"] and not t["selective"] and t["verdict"] == "PASS (NOT SELECTIVE)"
    # removing winning trades fails
    rows, days = _test_rows(bad=200.0, other=-50.0)
    assert evaluate_on_test(rows, c, days, n_tested=2)["verdict"] == "FAIL"


def test_back_inside() -> None:
    assert back_inside([110.0, 105.0], 104.0, 100.0) is False
    assert back_inside([110.0, 103.0], 104.0, 100.0) is True
    assert back_inside([math.nan], 104.0, 100.0) is None


def test_breakout_strength_and_history_report() -> None:
    up = Breakout(date(2022, 1, 3), 1, 110.0, 105.0, 100.0, {15: False, 30: True}, "SMALL", -10.0)
    down = Breakout(date(2022, 1, 4), -1, 99.0, 105.0, 100.0, {15: True, 30: True}, "LARGE", 5.0)
    assert up.strength == pytest.approx(1.0) and down.strength == pytest.approx(0.2)
    rep = history_report([up, down] * 5)
    assert rep["overall"]["n"] == 10 and rep["overall"]["false_30m_pct"] == 100.0
    assert rep["overall"]["false_15m_pct"] == 50.0
    assert rep["trade_result_30m"]["false"]["trades"] == 10


def test_the_gate_only_says_no_and_only_once_a_condition_is_known() -> None:
    f = [FilterSpec("ORB", "C3_ER30", "CHOP")]
    b: dict[str, str | None] = {"C3_ER30": "CHOP"}
    d = decide(D, b, f)
    assert d["ORB"].verdict == SKIP and d["ORB"].from_time == "09:45"
    assert d["VWAP_EMA"].verdict == ALLOW
    assert decide(D, b, f, now_minute=9 * 60 + 30)["ORB"].verdict == ALLOW
    assert decide(D, {"C3_ER30": None}, f)["ORB"].verdict == ALLOW
    assert decide(D, {"C3_ER30": "TREND"}, f)["ORB"].verdict == ALLOW
    assert decide(D, b, [])["ORB"].verdict == ALLOW


def test_filter_specs_are_validated() -> None:
    with pytest.raises(ValueError):
        FilterSpec("ORB", "C3_ER30", "SIDEWAYS")
    with pytest.raises(ValueError):
        FilterSpec("IRON_CONDOR", "C3_ER30", "CHOP")


def test_day_features_value_lookup() -> None:
    f = DayFeatures(D, 1.0, 1.0, 1.0, 1.0, 0.1, 0.2, 0.3, 0.4, False)
    assert [f.value(c) for c in ("C1_GAP", "C2_OR_WIDTH", "C3_ER30", "C4_VIX_CHANGE")] == [0.1, 0.2, 0.3, 0.4]
