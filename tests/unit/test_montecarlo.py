"""Study T2 simulator: shapes, the replayed guard, drawdown depth and duration, reproducibility (synthetic)."""

from __future__ import annotations

import numpy as np
import pytest

from research.montecarlo.registration import EXPECTANCIES_R, RISK_PER_TRADE, SHAPES
from research.montecarlo.simulate import Scenario, Shape, drawdowns, render, run, scenarios, simulate, summarise

ALWAYS_MAX_LOSS = Shape(win_prob=0.0, max_loss_prob=1.0, partial_r=-0.5, win_r=0.1)


@pytest.mark.parametrize("name", list(SHAPES))
@pytest.mark.parametrize("e", EXPECTANCIES_R)
def test_solved_shapes_have_the_target_expectancy(name: str, e: float) -> None:
    s = Shape.solved(*SHAPES[name], e)
    assert s.mean == pytest.approx(e, abs=1e-12) and s.win_r > 0
    stressed = Shape.solved(*SHAPES[name], e, tail_multiple=1.25)
    assert stressed.max_loss_r == -1.25 and stressed.mean < e  # the stress tail is applied after solving


def test_inverse_cdf_draws_have_the_shape_probabilities() -> None:
    s = Shape.solved(0.70, 0.10, -0.5, 0.0)
    out = s.outcome(np.random.default_rng(1).random(200_000))
    assert np.mean(out == -1.0) == pytest.approx(0.10, abs=0.005)
    assert np.mean(out == -0.5) == pytest.approx(0.20, abs=0.005)
    assert np.mean(out == s.win_r) == pytest.approx(0.70, abs=0.005)
    assert out.mean() == pytest.approx(0.0, abs=0.01)


def test_invalid_shapes_are_refused() -> None:
    with pytest.raises(ValueError):
        Shape.solved(0.9, 0.2, -0.5, 0.0)
    with pytest.raises(ValueError):
        Shape.solved(0.1, 0.1, -0.9, -2.0)  # no positive win size gives a mean of -2 R
    assert Shape.solved(0.5, 0.1, -0.5, 0.0).win_r == pytest.approx(0.6)


def test_the_guard_sizes_by_the_remaining_daily_allowance_and_stops_at_the_cap() -> None:
    sc = Scenario("IRON_FLY_LEG_STOPS", 0.0, 3000.0, 1000.0, "STRESS")
    sim = simulate(sc, paths=3, days=2, shape=ALWAYS_MAX_LOSS, regime=(4, 1.0, "independent"))
    # trade 1: 3 lots, -3000; trade 2: budget min(3000, 2000) -> 2 lots, -2000; then the cap: no more trades
    assert np.allclose(sim["pnl"], -5000.0) and np.all(sim["traded"] == 2)


def test_the_stress_tail_can_overshoot_the_cap_and_is_reported() -> None:
    sc = Scenario("IRON_FLY_LEG_STOPS", 0.0, 3000.0, 700.0, "STRESS")
    stressed = Shape(0.0, 1.0, -0.5, 0.1, max_loss_r=-1.25)
    sim = simulate(sc, paths=2, days=1, shape=stressed, regime=(4, 1.25, "independent"))
    # S1: 4 lots (2,800 R) -> -3,500; remaining 1,500 -> 2 lots (1,400 R) -> -1,750: day loss 5,250 > 5,000
    assert np.allclose(sim["pnl"][:, :, 0], -5250.0)
    # S2 then has only 4,750 of the global 10,000 left: -3,500, then min(1,500, 1,250) -> 1 lot -> -875
    assert np.allclose(sim["pnl"][:, :, 1], -4375.0)
    s = summarise(sc, sim)
    assert s["result"]["S1"]["days_over_cap"] == 2 and not s["fits_caps"]


def test_three_losses_in_a_row_pause_the_strategy_for_the_day() -> None:
    sc = Scenario("IRON_FLY_LEG_STOPS", 0.0, 1000.0, 1000.0, "STRESS")
    small = Shape(0.0, 0.0, -0.5, 0.1)  # every trade a partial loss of 0.5 R = Rs 500
    sim = simulate(sc, paths=2, days=3, shape=small, regime=(4, 1.0, "independent"))
    assert np.allclose(sim["pnl"], -1500.0) and np.all(sim["traded"] == 3)


def test_the_global_cap_binds_the_second_strategy() -> None:
    sc = Scenario("IRON_FLY_LEG_STOPS", 0.0, 3000.0, 1000.0, "STRESS")
    sim = simulate(sc, paths=1, days=1, shape=ALWAYS_MAX_LOSS, regime=(4, 1.0, "comonotonic"),
                   strategy_cap=5000.0, global_cap=8000.0)
    assert sim["pnl"][0, 0, 0] == -5000.0 and sim["pnl"][0, 0, 1] == -3000.0


def test_drawdown_depth_and_longest_spell() -> None:
    daily = np.asarray([[10.0, -5.0, -3.0, 10.0, -4.0, 1.0], [1.0, 1.0, 1.0, 1.0, 1.0, 1.0]])
    depth, longest = drawdowns(daily)
    assert depth.tolist() == [8.0, 0.0] and longest.tolist() == [3, 0]
    _, open_end = drawdowns(np.asarray([[-1.0, -1.0, -1.0]]))
    assert open_end.tolist() == [3]


def test_results_reproduce_with_the_seed_and_the_grid_is_the_registered_one() -> None:
    sc = Scenario("CREDIT_SPREAD_HELD", 0.0, 3000.0, 2000.0, "BASE")
    a, b = simulate(sc, paths=50, days=20), simulate(sc, paths=50, days=20)
    assert np.array_equal(a["pnl"], b["pnl"])
    assert len(scenarios()) == 3 * 3 * 3 * 3 * len(RISK_PER_TRADE)
    assert len({(s.shape, s.expectancy, s.risk_per_trade, s.max_loss_per_lot, s.regime) for s in scenarios()}) == \
        len(scenarios())


def test_a_small_full_run_renders() -> None:
    rep = run(paths=20, days=10)
    assert len(rep["scenarios"]) == len(scenarios())
    assert set(rep["solved_win_r"]) == set(SHAPES)
    # a Rs 1,500 budget never buys a Rs 2,000-max-loss lot: no trades, so never counted as a trading result
    no_trade = [r for r in rep["scenarios"] if r["risk_per_trade"] == 1500 and r["max_loss_per_lot"] == 2000]
    assert no_trade and all(r["result"]["S1"]["trades_per_year_mean"] == 0 for r in no_trade)
    assert set(rep["largest_acceptable_risk_at_e0_trading"]) == set(rep["largest_acceptable_risk_at_e0"])
    for k, v in rep["largest_acceptable_risk_at_e0_trading"].items():
        assert v is None or v >= float(k.rsplit("|", 1)[1])  # a trading budget buys at least one lot
    lines = render(rep)
    assert lines[0].startswith("Study T2") and any("Rs 3,000 fits" in x for x in lines)
