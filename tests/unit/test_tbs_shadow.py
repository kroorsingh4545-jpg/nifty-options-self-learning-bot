"""TBS shadow simulators S1 / S2 (tbs.v1) on SYNTHETIC recorded quotes."""

from __future__ import annotations

import ast
from collections.abc import Callable
from datetime import date, time
from pathlib import Path

from research.multileg.legs import covered
from research.orb_study.options import Fills
from research.tbs_shadow.registration import MAX_LOTS
from research.tbs_shadow.simulate import (
    Chain,
    Q,
    Series,
    Side,
    buy_price,
    legs_of,
    lots_for,
    render,
    run,
    run_session,
    run_trade,
    s1_sides,
    s2_sides,
    sell_price,
)

DAY = date(2026, 11, 18)
LOT = 65
CHARGE = 20.0
F = Fills(quote=lambda m: (m, m), charges=lambda side, qty, price: CHARGE, slippage=0.05, tick=0.05, lot=LOT)


def to_ms(d: date, t: time) -> int:
    return (d.toordinal() * 86_400 + t.hour * 3600 + t.minute * 60 + t.second) * 1000


Path_ = Callable[[int], float | None]  # minute of the day -> mid (None = no quote)


def series(mid: Path_, *, half: float = 0.25, delta: float | None = None) -> Series:
    qs = []
    for m in range(9 * 60 + 15, 15 * 60 + 31):
        x = mid(m)
        if x is not None:
            qs.append(Q(to_ms(DAY, time(m // 60, m % 60)), round(x - half, 2), round(x + half, 2), delta))
    return Series(qs)


def flat(x: float) -> Path_:
    return lambda m: x


def chain(options: dict[tuple[float, bool], Series], *, spot: float | None = 24510.0, dte: int = 1) -> Chain:
    return Chain(DAY, date(2026, 11, 19), dte, options, lambda ms: spot, to_ms)


def fly(short: Path_ | None = None, *, call_short: Path_ | None = None, wing: Path_ | None = None,
        wing_mid: float = 12.0, short_mid: float = 25.0) -> dict[tuple[float, bool], Series]:
    return {(24500.0, True): series(call_short or short or flat(short_mid)),
            (24500.0, False): series(short or flat(short_mid)),
            (24550.0, True): series(wing or flat(wing_mid)), (24450.0, False): series(wing or flat(wing_mid))}


def at(h: int, m: int) -> int:
    return h * 60 + m


# --------------------------------------------------------------------------- #
# Fills, sizing, defined risk
# --------------------------------------------------------------------------- #


def test_fills_cross_the_recorded_spread_plus_slippage() -> None:
    assert sell_price(24.75, F) == 24.70 and buy_price(25.25, F) == 25.30
    assert sell_price(0.02, F) == 0.05  # never below one tick


def test_lots_follow_the_budget_and_the_caps() -> None:
    assert lots_for(966.0, 1798.0) == 1
    assert lots_for(1001.0, 1000.0) == 0  # one lot already above Rs 1,000 of risk
    assert lots_for(300.0, 2400.0) == 2  # Rs 5,000 worst case at expiry binds
    assert lots_for(10.0, 10.0) == MAX_LOTS
    assert lots_for(100.0, float("inf")) == 0


def test_every_structure_is_covered() -> None:
    for sides in ([Side(True, 24500, 24550), Side(False, 24500, 24450)],
                  [Side(True, 24750, 24800), Side(False, 24300, 24250)]):
        assert covered(legs_of(sides))


# --------------------------------------------------------------------------- #
# S1
# --------------------------------------------------------------------------- #


def test_s1_flat_day_is_traded_at_one_lot_and_loses_only_costs() -> None:
    out = run_session(chain(fly()), F)["S1"]
    assert out["outcome"] == "TRADED" and out["lots"] == 1
    # shorts sold at 24.70, wings bought at 12.30: risk per lot (both sides at the 20 % stop) Rs 966
    assert out["risk_per_lot"] == 966.0 and out["max_loss_per_lot"] == 1798.0
    assert out["exit"] == "TIME_EXIT" and all(s["closed_at"] == "15:05:00" for s in out["sides"])
    # each side: short 24.70 -> 25.30, wing 12.30 -> 11.70: -1.20 x 2 sides x 65 - 8 orders x Rs 20
    assert out["net"] == -156.0 - 160.0


def test_s1_a_call_side_stop_closes_only_that_side() -> None:
    rise = lambda m: 25.0 if m < at(10, 0) else 31.0  # noqa: E731  >= 1.20 x 25 from 10:00
    out = run_session(chain(fly(call_short=rise)), F)["S1"]
    assert out["outcome"] == "TRADED" and out["exit"] == "SIDE_STOP"
    ce, pe = out["sides"]
    assert (ce["reason"], ce["closed_at"]) == ("SIDE_STOP", "10:00:00")
    assert (pe["reason"], pe["closed_at"]) == ("TIME_EXIT", "15:05:00")
    assert ce["short_px1"] == 31.30


def test_s1_position_stop_at_the_planned_risk() -> None:
    short = lambda m: 25.0 if m < at(11, 0) else 29.75  # noqa: E731  +19 %: no side stop
    wing = lambda m: 12.0 if m < at(11, 0) else 1.0  # noqa: E731
    out = run_session(chain(fly(short, wing=wing)), F)["S1"]
    assert out["outcome"] == "TRADED" and out["exit"] == "POSITION_STOP"
    assert all(s["reason"] == "POSITION_STOP" and s["closed_at"] == "11:00:00" for s in out["sides"])
    assert out["net"] <= -out["planned_risk"]


def test_s1_too_rich_for_the_budget_is_no_trade_but_keeps_a_descriptive_one_lot_run() -> None:
    out = run_session(chain(fly(short_mid=40.0, wing_mid=20.0)), F)["S1"]
    assert out["outcome"] == "NO_TRADE_RISK" and out["lots"] == 0 and out["risk_per_lot"] > 1000
    assert "net" not in out
    assert out["unsized_1_lot"]["outcome"] == "TRADED" and out["unsized_1_lot"]["net"] is not None


def test_s1_missing_wing_or_spot_is_no_data() -> None:
    opts = fly()
    del opts[(24550.0, True)]
    out = run_session(chain(opts), F)["S1"]
    assert out["outcome"] == "NO_DATA" and "wing" in out["why"]
    assert run_session(chain(fly(), spot=None), F)["S1"]["outcome"] == "NO_DATA"


def test_s1_atm_is_the_strike_nearest_the_spot_tie_lower() -> None:
    opts = {**fly(), (24550.0, False): series(flat(40.0))}
    sides, _ = s1_sides(chain(opts), to_ms(DAY, time(9, 20)), 24525.0)
    assert sides is not None and sides[0].short == 24500.0


def test_a_stale_leg_at_the_exit_uses_its_last_quote_and_is_flagged() -> None:
    gone = lambda m: 25.0 if m < at(14, 0) else None  # noqa: E731
    out = run_trade(chain(fly(call_short=gone)), [Side(True, 24500, 24550), Side(False, 24500, 24450)],
                    time(9, 20), 0.20, F)
    assert out["outcome"] == "TRADED" and out["stale"] and out["sides"][0]["stale"]


# --------------------------------------------------------------------------- #
# S2
# --------------------------------------------------------------------------- #


def s2_chain(*, call_deltas: dict[float, float], put_deltas: dict[float, float]) -> Chain:
    opts: dict[tuple[float, bool], Series] = {}
    for k, d in call_deltas.items():
        opts[(k, True)] = series(flat(30.0 * d), delta=d, half=0.1)
    for k, d in put_deltas.items():
        opts[(k, False)] = series(flat(30.0 * -d), delta=d, half=0.1)
    return chain(opts, spot=24510.0)


def test_s2_picks_the_recorded_delta_closest_to_0_15_with_a_wing_one_strike_out() -> None:
    ch = s2_chain(call_deltas={24700: 0.22, 24750: 0.16, 24800: 0.12, 24850: 0.08},
                  put_deltas={24300: -0.15, 24250: -0.10, 24200: -0.06})
    sides, _ = s2_sides(ch, to_ms(DAY, time(13, 30)), 24510.0)
    assert sides == [Side(True, 24750, 24800), Side(False, 24300, 24250)]
    out = run_session(ch, F)["S2"]
    assert out["outcome"] in ("TRADED", "NO_TRADE_RISK")
    assert [s["short"] for s in out["strikes"]] == [24750, 24300]


def test_s2_without_a_strike_in_the_delta_range_is_no_data() -> None:
    ch = s2_chain(call_deltas={24700: 0.30, 24750: 0.25}, put_deltas={24300: -0.15, 24250: -0.10})
    out = run_session(ch, F)["S2"]
    assert out["outcome"] == "NO_DATA" and "call" in out["why"]


def test_s2_without_a_recorded_wing_is_no_data() -> None:
    ch = s2_chain(call_deltas={24750: 0.15}, put_deltas={24300: -0.15, 24250: -0.10})
    assert run_session(ch, F)["S2"]["outcome"] == "NO_DATA"


# --------------------------------------------------------------------------- #
# Report and isolation
# --------------------------------------------------------------------------- #


def test_the_report_is_shadow_only_and_insufficient_with_few_sessions() -> None:
    rep = run([chain(fly())], F)
    assert rep["shadow_only"] is True and rep["study"] == "tbs.v1"
    s1 = rep["summary"]["S1"]
    assert s1["sessions"] == 1 and s1["traded_sized"] == 1 and s1["status"] == "INSUFFICIENT"
    assert rep["summary"]["S2"]["no_data"] == 1
    lines = render(rep)
    assert any("SHADOW ONLY" in ln for ln in lines)
    s2 = next(ln for ln in lines if ln.strip().startswith("S2 2026-11-18"))
    assert "None" not in s2 and "delta" in s2  # the NO_DATA reason is shown


def test_the_simulator_cannot_reach_a_broker_or_the_bot() -> None:
    root = Path(__file__).resolve().parents[2] / "research" / "tbs_shadow"
    for path in root.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
                for n in names:
                    assert n.split(".")[0] not in {"broker", "execution", "risk", "runtime", "strategies", "core",
                                                   "config", "data", "requests", "httpx", "websockets"}, (path, n)
