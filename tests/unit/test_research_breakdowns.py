"""Research metrics: drawdown depth and duration, per-weekday / DTE / VIX-tercile breakdowns (pure)."""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pytest

from research.orb_study.stats import (
    breakdowns,
    drawdown_spells,
    dte_key,
    grouped,
    max_drawdown,
    tercile_cuts,
    tercile_key,
    weekday_key,
)


def test_drawdown_depth_and_duration_of_a_known_path() -> None:
    # equity: 10, 5, 2, 12 (recovered on day 4), 8, 9 (still under at the end)
    sums = np.asarray([10.0, -5.0, -3.0, 10.0, -4.0, 1.0])
    dd = drawdown_spells(sums)
    assert dd["max_drawdown"] == pytest.approx(max_drawdown(sums)) == pytest.approx(8.0)
    assert dd["spells"] == 2
    assert dd["deepest_spell_days"] == 3  # days 2, 3 and the recovery day 4
    assert dd["longest_days"] == 3
    assert dd["underwater_at_end_days"] == 2


def test_no_drawdown_and_empty_series() -> None:
    assert drawdown_spells(np.asarray([1.0, 2.0, 0.0]))["spells"] == 0
    empty = drawdown_spells(np.asarray([]))
    assert empty["max_drawdown"] == 0.0 and empty["longest_days"] == 0


def test_a_loss_from_the_start_counts_against_a_zero_peak() -> None:
    dd = drawdown_spells(np.asarray([-2.0, -1.0, 1.0]))
    assert dd["max_drawdown"] == pytest.approx(3.0) and dd["underwater_at_end_days"] == 3


def test_keys() -> None:
    assert weekday_key(date(2026, 12, 1)) == "Tue"
    assert [dte_key(x) for x in (0, 1, 3, 4, 9, None, -1)] == ["0", "1", "3", "4+", "4+", "n/a", "n/a"]
    cuts = tercile_cuts([1.0, 2.0, 3.0, 4.0, 5.0, 6.0])
    assert cuts[0] < cuts[1]
    assert [tercile_key(x, cuts) for x in (1.0, 3.5, 6.0, None)] == ["LOW", "MID", "HIGH", "n/a"]
    with pytest.raises(ValueError):
        tercile_cuts([float("nan")])


def test_breakdowns_group_by_weekday_dte_and_vix() -> None:
    monday = date(2026, 11, 30)
    days = [monday, monday, monday + timedelta(days=1), monday + timedelta(days=7)]
    values = [100.0, -50.0, -30.0, 20.0]
    out = breakdowns(days, values, dte=[1, 1, 0, 1], vix=[12.0, 12.0, 20.0, 15.0], vix_cuts=(13.0, 18.0))
    assert out["by_weekday"]["Mon"]["trades"] == 3 and out["by_weekday"]["Tue"]["total"] == -30.0
    assert out["by_dte"]["0"]["trades"] == 1 and out["by_dte"]["1"]["total"] == 70.0
    assert set(out["by_vix_tercile"]) == {"LOW", "MID", "HIGH"} and out["vix_cuts"] == [13.0, 18.0]
    assert out["drawdown"]["max_drawdown"] == pytest.approx(30.0)
    assert "by_vix_tercile" not in breakdowns(days, values, vix=[1.0] * 4)  # no training cuts, no VIX rows
    with pytest.raises(ValueError):
        breakdowns(days, values[:2])


def test_grouped_adds_each_groups_drawdown() -> None:
    d = date(2026, 1, 5)
    g = grouped(["a", "a", "b"], [5.0, -8.0, 1.0], [d, d + timedelta(days=1), d])
    assert g["a"]["max_drawdown"] == pytest.approx(8.0) and g["b"]["max_drawdown"] == 0.0
