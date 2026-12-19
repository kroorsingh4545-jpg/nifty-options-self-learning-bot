"""Study S9 (research/s9/PREREGISTRATION.md): feature pipeline without look-ahead, the A-D pass
rule, the models and the run-once stages, on synthetic data only."""

from __future__ import annotations

import math
from datetime import date, time, timedelta

import numpy as np
import pytest

from research.orb_study.data import BARS, Session, bar_start, make_session
from research.s9.features import (
    DECISION_TIMES,
    FEATURES,
    HORIZON,
    DecisionRow,
    decision_bar,
    decision_rows,
    features_at,
)
from research.s9.models import Boosted, Logistic, accuracy, block_bootstrap_accuracy, log_loss
from research.s9.study import Dataset, final_stage, pass_rule, profit_factor, render_markdown, validation_stage

DAY = date(2025, 3, 4)  # a Tuesday


def session(seed: int = 1, day: date = DAY) -> Session:
    rng = np.random.default_rng(seed)
    c = 24_000 + np.cumsum(rng.normal(0, 4, BARS))
    o = np.concatenate(([c[0] - 3], c[:-1]))
    bars = {bar_start(m): (float(o[m]), float(max(o[m], c[m]) + 2), float(min(o[m], c[m]) - 2), float(c[m]))
            for m in range(BARS)}
    vix = {bar_start(m): 13.0 + 0.001 * m for m in range(BARS)}
    return make_session(day, bars, vix, 12.8)


KW = {"prev_close": 23_950.0, "vix_prev_close": 12.8, "dte": 0}


# --------------------------------------------------------------------------- #
# Features: only data <= t
# --------------------------------------------------------------------------- #


def test_decision_points_every_15_minutes_and_targets_stay_inside_the_day() -> None:
    assert len(DECISION_TIMES) == 21 and DECISION_TIMES[0] == time(9, 30) and DECISION_TIMES[-1] == time(14, 30)
    assert all((datetime_minutes(b) - datetime_minutes(a)) == 15 for a, b in zip(DECISION_TIMES, DECISION_TIMES[1:],
                                                                                    strict=False))
    m = decision_bar(time(9, 30))
    assert bar_start(m) == time(9, 29)  # the bar that ends at 09:30
    last = decision_bar(DECISION_TIMES[-1]) + HORIZON
    assert bar_start(last) == time(14, 59) and last < BARS  # the last target closes at 15:00


def datetime_minutes(t: time) -> int:
    return t.hour * 60 + t.minute


def test_every_feature_uses_only_bars_up_to_the_decision_time() -> None:
    base = session()
    rng = np.random.default_rng(99)
    for t in DECISION_TIMES:
        m = decision_bar(t)
        before = features_at(base, m, **KW)
        assert before is not None and set(before) == set(FEATURES)
        future = session()
        n = BARS - (m + 1)
        for arr in (future.o, future.h, future.lo, future.c, future.vix):
            arr[m + 1:] = rng.uniform(1, 100_000, n)  # every bar after t replaced by noise
        assert features_at(future, m, **KW) == before, t


def test_feature_values_match_their_definitions() -> None:
    s = session()
    m = decision_bar(time(10, 0))
    x = features_at(s, m, **KW)
    assert x is not None
    assert x["r5"] == pytest.approx(math.log(s.c[m] / s.c[m - 5]))
    assert x["r60"] == pytest.approx(math.log(s.c[m] / s.o[0]))  # m - 60 < 0: the day's open
    assert x["ret_open"] == pytest.approx(math.log(s.c[m] / s.o[0]))
    assert x["gap"] == pytest.approx(math.log(s.o[0] / 23_950.0))
    or_hi, or_lo = float(np.max(s.h[:15])), float(np.min(s.lo[:15]))
    assert x["or_pos"] == pytest.approx((s.c[m] - or_lo) / (or_hi - or_lo))
    assert x["tod"] == 45.0 and x["dow"] == 1.0 and x["dte"] == 0.0
    assert x["vix"] == pytest.approx(s.vix[m]) and x["vix_chg"] == pytest.approx(s.vix[m] - 12.8)
    assert x["rv30"] == pytest.approx(float(np.std(np.diff(np.log(s.c[m - 30: m + 1])), ddof=1)))


def test_target_is_the_close_30_minutes_later_and_a_tie_is_down() -> None:
    s = session()
    rows, dropped = decision_rows(s, **KW)
    assert dropped == 0 and len(rows) == 21
    r = rows[0]
    assert r.spot == s.c[r.m] and r.spot_after == s.c[r.m + 30]
    assert r.y == int(s.c[r.m + 30] > s.c[r.m]) and r.ret30 == pytest.approx(s.c[r.m + 30] - s.c[r.m])
    s.c[r.m + 30] = s.c[r.m]
    assert decision_rows(s, **KW)[0][0].y == 0


def test_a_missing_input_drops_the_point_and_a_missing_minute_is_carried_forward() -> None:
    assert decision_rows(session(), prev_close=None, vix_prev_close=12.8, dte=0) == ([], 21)
    s = session()
    m = decision_bar(time(11, 0))
    s.c[m + HORIZON] = np.nan  # 11:30's bar: 11:00 loses its target and 11:30 its own close
    rows, dropped = decision_rows(s, **KW)
    assert dropped == 2 and {r.m for r in rows}.isdisjoint({m, m + HORIZON}) and len(rows) == 19
    s2 = session()
    s2.c[m - 3] = np.nan  # a missing minute inside a window: carried forward, the point stays
    assert features_at(s2, m, **KW) is not None


# --------------------------------------------------------------------------- #
# The pass rule
# --------------------------------------------------------------------------- #

GOOD_Q = [{"quarter": f"2026-Q{q}", "accuracy": 0.56, "net": 1000.0} for q in (1, 2, 3, 4)]
GOOD = {"accuracy": 0.55, "ci_low": 0.52, "log_loss_model": 0.68, "log_loss_coin": math.log(2), "log_loss_up": 0.69,
        "net": 50_000.0, "profit_factor": 1.3, "quarters": GOOD_Q}


def test_all_four_conditions_pass() -> None:
    v = pass_rule(**GOOD)
    assert v["verdict"] == "PASS" and v["A"] and v["B"] and v["C"] and v["D"]


@pytest.mark.parametrize(("change", "fails"), [
    ({"accuracy": 0.5299}, "A"), ({"ci_low": 0.50}, "A"),  # the CI low bound must be ABOVE 50 %
    ({"log_loss_model": math.log(2)}, "B"), ({"log_loss_model": 0.6905, "log_loss_up": 0.69}, "B"),
    ({"net": -1.0}, "C"), ({"profit_factor": 1.1}, "C"),  # profit factor must be ABOVE 1.1
])
def test_any_single_failure_is_a_fail(change: dict[str, float], fails: str) -> None:
    v = pass_rule(**{**GOOD, **change})
    assert v["verdict"] == "FAIL" and not v[fails]


def test_boundaries_that_pass() -> None:
    assert pass_rule(**{**GOOD, "accuracy": 0.53})["A"]  # accuracy >= 53 %
    assert pass_rule(**{**GOOD, "profit_factor": math.inf})["C"]  # no losing trade


def test_a_quarter_works_only_with_accuracy_above_half_and_positive_net() -> None:
    q = [dict(x) for x in GOOD_Q]
    q[0]["net"] = -5.0  # accurate but lost money
    q[1]["accuracy"] = 0.50  # made money but not above half
    v = pass_rule(**{**GOOD, "quarters": q})
    assert v["working_quarters"] == ["2026-Q3", "2026-Q4"] and not v["D"] and v["verdict"] == "FAIL"
    q[1]["accuracy"] = 0.51
    assert pass_rule(**{**GOOD, "quarters": q})["D"]  # three of four


def test_profit_factor() -> None:
    assert profit_factor([100.0, -50.0, 50.0]) == 3.0
    assert profit_factor([10.0]) == math.inf and profit_factor([]) == 0.0 and profit_factor([-1.0]) == 0.0


# --------------------------------------------------------------------------- #
# Models and metrics
# --------------------------------------------------------------------------- #


def _signal(n: int = 4000, seed: int = 3) -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    x = rng.normal(size=(n, 3))
    y = (rng.random(n) < 1 / (1 + np.exp(-2 * x[:, 0]))).astype(int)
    return x, y


def test_logistic_regression_finds_a_real_signal_and_shrinks_with_small_c() -> None:
    x, y = _signal()
    big, small = Logistic(c=10.0).fit(x, y), Logistic(c=1e-4).fit(x, y)
    assert big.w[0] > 1.5 and abs(big.w[1]) < 0.2 and abs(small.w[0]) < abs(big.w[0])
    assert accuracy(y, big.predict(x)) > 0.65 and log_loss(y, big.predict(x)) < math.log(2)


def test_boosting_is_deterministic() -> None:
    x, y = _signal()
    a = Boosted(2, 4, 0.05, 50).fit(x, y).predict(x)
    b = Boosted(2, 4, 0.05, 50).fit(x, y).predict(x)
    assert np.array_equal(a, b) and accuracy(y, a) > 0.65


def test_block_bootstrap_is_reproducible_and_brackets_the_accuracy() -> None:
    rng = np.random.default_rng(5)
    day = np.repeat(np.arange(200), 21)
    correct = rng.random(day.size) < 0.55
    lo, hi = block_bootstrap_accuracy(correct, day, draws=2000)
    assert (lo, hi) == block_bootstrap_accuracy(correct, day, draws=2000)
    assert lo < correct.mean() < hi and hi - lo < 0.05


def test_log_loss_clips_certain_wrong_answers() -> None:
    assert math.isfinite(log_loss(np.array([1, 0]), np.array([0.0, 1.0])))


# --------------------------------------------------------------------------- #
# Stages, on synthetic decision rows
# --------------------------------------------------------------------------- #


def _rows(first: date, last: date, *, edge: float, seed: int) -> list[DecisionRow]:
    """Three rows per weekday; with probability ``edge`` y follows r5, else it is random (0 = no signal)."""
    rng = np.random.default_rng(seed)
    out = []
    d = first
    while d <= last:
        if d.weekday() < 5:
            for t in DECISION_TIMES[:3]:
                x = {f: float(rng.normal()) for f in FEATURES}
                up = x["r5"] > 0 if rng.random() < edge else rng.random() < 0.5
                out.append(DecisionRow(d, t, decision_bar(t), 100.0, 100.0 + (1 if up else -1), int(up),
                                       1.0 if up else -1.0, x))
        d += timedelta(days=1)
    return out


def test_the_validation_stage_refuses_test_rows() -> None:
    rows = _rows(date(2024, 12, 30), date(2026, 1, 2), edge=0.0, seed=1)
    with pytest.raises(ValueError, match="TEST"):
        validation_stage(Dataset.of(rows), skipped=[], dropped={})


def test_a_real_edge_passes_and_no_edge_fails_end_to_end() -> None:
    def net(r: DecisionRow, direction: int) -> float:
        return 100.0 * direction * r.ret30 - 20.0  # right call +80, wrong call -120

    hist = _rows(date(2022, 1, 1), date(2025, 12, 31), edge=0.8, seed=2)
    rep = final_stage(Dataset.of(hist), Dataset.of(_rows(date(2026, 1, 1), date(2026, 12, 17), edge=0.8, seed=3)),
                      net, skipped=[{"day": "2026-11-30", "reason": "close-check"}], dropped={"points": 0})
    t = rep["test"]
    assert t["verdict"]["verdict"] == "PASS" and t["accuracy"] > 0.8 and len(t["quarters"]) == 4
    md = render_markdown(rep)
    assert md.startswith("# S9") and "**PASS.**" in md and "2026-11-30: close-check" in md
    noise = final_stage(Dataset.of(_rows(date(2022, 1, 1), date(2025, 12, 31), edge=0.0, seed=4)),
                        Dataset.of(_rows(date(2026, 1, 1), date(2026, 12, 17), edge=0.0, seed=5)), net,
                        skipped=[], dropped={})
    assert noise["test"]["verdict"]["verdict"] == "FAIL" and "**FAIL.**" in render_markdown(noise)
    assert len(rep["walk_forward"]) == 12 and rep["selection"]["best"]["family"] in ("logistic", "boosted")
