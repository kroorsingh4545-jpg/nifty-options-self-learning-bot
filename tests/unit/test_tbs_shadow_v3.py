"""TBS shadow tbs.v3: S1b's stop counts the price loss only (mids); everything else is tbs.v2. SYNTHETIC quotes."""

from __future__ import annotations

from datetime import time

import pytest

from research.tbs_shadow import v2, v3
from research.tbs_shadow.registration_v3 import VARIANTS as V3_VARIANTS
from research.tbs_shadow.simulate import Chain, Q, Series, Side, run_trade
from tests.unit.test_tbs_shadow import DAY, F, Path_, at, chain, flat, fly, to_ms


def wide_after(mid: Path_, from_minute: int, half: float) -> Series:
    """Quotes whose spread widens to +/- ``half`` from ``from_minute`` on (mids unchanged)."""
    qs = []
    for m in range(9 * 60 + 15, 15 * 60 + 31):
        x = mid(m)
        if x is not None:
            h = half if m >= from_minute else 0.25
            qs.append(Q(to_ms(DAY, time(m // 60, m % 60)), round(x - h, 2), round(x + h, 2)))
    return Series(qs)


def fly_wide(from_minute: int, half: float) -> Chain:
    opts = {(24500.0, True): wide_after(flat(25.0), from_minute, half),
            (24500.0, False): wide_after(flat(25.0), from_minute, half),
            (24550.0, True): wide_after(flat(12.0), from_minute, half),
            (24450.0, False): wide_after(flat(12.0), from_minute, half)}
    return chain(opts)


def test_flat_day_s1b_is_held_to_the_time_exit_and_costs_are_in_the_result() -> None:
    out = v3.run([chain(fly())], F)["sessions"]["S1b"][0]
    assert out["exit"] == "TIME_EXIT" and all(s["closed_at"] == "15:05:00" for s in out["sides"])
    assert out["net"] == -316.0  # crossing the spreads + slippage + 8 charges, all in the result
    assert out["r"] == 1798.0  # R unchanged from tbs.v2


def test_wider_spreads_alone_never_trigger_the_v3_stop_but_did_in_v2() -> None:
    ch = fly_wide(at(10, 0), 8.0)  # mids flat, spreads +/- 8 from 10:00: a pure cost (~Rs 2,300 to close), no move
    old = v2.run([ch], F)["sessions"]["S1b"][0]
    new = v3.run([ch], F)["sessions"]["S1b"][0]
    assert old["exit"] == "POSITION_STOP"  # v2 counted the cost of closing
    assert new["exit"] == "TIME_EXIT"  # v3 counts the price loss only
    assert new["net"] < -316.0  # the wider spreads still cost money at the exit


def test_a_price_loss_at_the_max_loss_stops_s1b() -> None:
    # entry mids: shorts 25, wings 12 -> mid credit 26, max loss (50 - 26) x 65 = Rs 1,560
    short = lambda m: 25.0 if m < at(11, 0) else 60.0  # noqa: E731
    wing = lambda m: 12.0 if m < at(11, 0) else 1.0  # noqa: E731
    out = v3.run([chain(fly(short, wing=wing))], F)["sessions"]["S1b"][0]
    assert out["exit"] == "POSITION_STOP" and all(s["closed_at"] == "11:00:00" for s in out["sides"])


def test_a_price_loss_below_the_max_loss_does_not_stop_s1b() -> None:
    short = lambda m: 25.0 if m < at(11, 0) else 30.0  # noqa: E731  price loss (5 - 3) x 2 x 65 = Rs 260
    wing = lambda m: 12.0 if m < at(11, 0) else 15.0  # noqa: E731
    out = v3.run([chain(fly(short, wing=wing))], F)["sessions"]["S1b"][0]
    assert out["exit"] == "TIME_EXIT"


def test_the_price_stop_is_registered_only_without_side_stops() -> None:
    sides = [Side(True, 24500, 24550), Side(False, 24500, 24450)]
    with pytest.raises(ValueError, match="without side stops"):
        run_trade(chain(fly()), sides, time(9, 20), 0.2, F, lots=1, side_stops=True, position_stop="MAX_LOSS_PRICE")


def test_every_other_variant_is_exactly_tbs_v2() -> None:
    rise = lambda m: 25.0 if m < at(10, 0) else 31.0  # noqa: E731
    ch = chain(fly(call_short=rise))
    old, new = v2.run([ch], F), v3.run([ch], F)
    assert new["study"] == "tbs.v3" and old["study"] == "tbs.v2"
    assert set(new["sessions"]) == set(V3_VARIANTS)
    for name in V3_VARIANTS:
        if name != "S1b":
            assert new["sessions"][name] == old["sessions"][name], name
    assert new["judged_from"] == old["judged_from"] == "2026-12-07"
