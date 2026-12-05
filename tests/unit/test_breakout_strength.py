"""Study S8 (weak vs strong ORB breakouts): skip rule, training choice, per-trade pass rule."""

from __future__ import annotations

from datetime import date

from research.breakout_strength.study import (
    SRow,
    eligible,
    evaluate,
    evaluate_on_test,
    run,
    skipped,
    tercile_of,
)


def _rows(years: tuple[int, ...], weak: float, strong: float, noise: float = 0.0) -> list[SRow]:
    """Per year 40 sessions, 4 trades each: two weak (strength 0.05), two strong (0.5), each pair +-400 around its
    level (so both groups have wins and losses), plus day-level noise."""
    out = []
    for y in years:
        for k in range(40):
            d = date(y, 1 + k // 4, 1 + 7 * (k % 4))
            e = noise * (((k * 37 + y) % 7) - 3) / 3
            for j in (-1, 1):
                out.append(SRow(d, weak + e + 400 * j, 0.05, {15: True, 30: True}))
                out.append(SRow(d, strong + e + 400 * j, 0.5, {15: False, 30: False}))
    return out


def test_only_signals_at_or_below_the_cut_are_skipped() -> None:
    d = date(2025, 1, 6)
    assert skipped(SRow(d, 0.0, 0.1, {}), 0.1) and not skipped(SRow(d, 0.0, 0.11, {}), 0.1)
    assert not skipped(SRow(d, 0.0, None, {}), 0.1)  # unknown strength is never skipped


def test_the_primary_metric_is_the_kept_mean_not_the_total() -> None:
    rows = _rows((2025, 2026), weak=-300.0, strong=-100.0)
    ev = evaluate(rows, 0.1, (2025, 2026))
    assert ev["mean_kept"] == -100.0 and ev["mean_all"] == -200.0 and ev["kept_minus_all"] == 100.0
    assert ev["share_removed"] == 0.5


def test_pass_still_losing_vs_pass_and_profitable_vs_fail() -> None:
    t = evaluate_on_test(_rows((2025, 2026), weak=-300.0, strong=-100.0, noise=50.0), 0.1)
    assert t["passed"] and t["verdict"] == "PASS (STILL LOSING)"
    t = evaluate_on_test(_rows((2025, 2026), weak=-300.0, strong=200.0, noise=50.0), 0.1)
    assert t["verdict"] == "PASS AND PROFITABLE"
    t = evaluate_on_test(_rows((2025, 2026), weak=100.0, strong=-100.0, noise=50.0), 0.1)
    assert t["verdict"] == "FAIL" and not t["conditions"]["kept_better_per_trade_2025_and_2026"]


def test_training_eligibility_needs_every_training_year() -> None:
    rows = _rows((2022, 2023), weak=-300.0, strong=-100.0) + _rows((2024,), weak=-100.0, strong=-300.0)
    ok, why = eligible(evaluate(rows, 0.1, (2022, 2023, 2024)))
    assert not ok and "kept trades not better per trade in 2024" in why


def test_run_chooses_on_training_only_and_reports_terciles() -> None:
    rows = _rows((2022, 2023, 2024), weak=-300.0, strong=-100.0, noise=50.0)
    rows += [SRow(date(2022, 6, 1 + k), -200.0, 0.2 + 0.001 * k, {}) for k in range(20)]
    rows += _rows((2025, 2026), weak=-300.0, strong=-100.0, noise=50.0)
    rep = run(rows)
    assert rep["chosen"] is not None and rep["test_2025_2026"]["verdict"].startswith("PASS")
    assert rep["trades"] == {"train": 500, "test": 320}
    assert tercile_of(None, (0.1, 0.2)) is None and tercile_of(0.3, (0.1, 0.2)) == "STRONG"
