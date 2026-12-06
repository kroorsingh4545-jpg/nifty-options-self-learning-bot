"""TBS shadow tbs.v4: S1c = S1's iron butterfly with wings at the recorded 0.15-delta strike and tbs.v3's price
stop; the five tbs.v3 variants unchanged. SYNTHETIC quotes."""

from __future__ import annotations

from datetime import time

import pytest

from research.tbs_shadow import v2, v3, v4
from research.tbs_shadow.registration_v4 import CONFIDENCE
from research.tbs_shadow.registration_v4 import VARIANTS as V4_VARIANTS
from research.tbs_shadow.simulate import Chain, Series, delta_wing, s1_delta_wing_sides
from tests.unit.test_tbs_shadow import DAY, F, Path_, at, chain, flat, series, to_ms

#: OTM distance from the ATM strike 24500 -> (wing mid, |delta|)
LADDER = {50: (12.0, 0.40), 100: (7.0, 0.28), 150: (4.0, 0.20), 200: (2.5, 0.14), 250: (1.5, 0.08)}


def delta_chain(*, call_short: Path_ | None = None, call_wing_200: Path_ | None = None,
                ladder: dict[int, tuple[float, float | None]] | None = None) -> Chain:
    opts: dict[tuple[float, bool], Series] = {(24500.0, True): series(call_short or flat(25.0), delta=0.52),
                                              (24500.0, False): series(flat(25.0), delta=-0.48)}
    for d, (mid, dl) in (ladder or LADDER).items():
        call_mid = call_wing_200 if (d == 200 and call_wing_200 is not None) else flat(mid)
        opts[(24500.0 + d, True)] = series(call_mid, delta=dl)
        opts[(24500.0 - d, False)] = series(flat(mid), delta=None if dl is None else -dl)
    return chain(opts)


def ms920() -> int:
    return to_ms(DAY, time(9, 20))


def test_each_wing_is_the_recorded_strike_nearest_0_15_delta() -> None:
    sides, why = s1_delta_wing_sides(delta_chain(), ms920(), 24510.0, 0.15)
    assert why == "" and sides is not None
    assert [(s.call, s.short, s.wing) for s in sides] == [(True, 24500.0, 24700.0), (False, 24500.0, 24300.0)]


def test_a_tie_takes_the_further_otm_strike() -> None:
    ladder: dict[int, tuple[float, float | None]] = {50: (12.0, 0.40), 100: (7.0, 0.17), 150: (4.0, 0.13)}
    assert delta_wing(delta_chain(ladder=ladder), ms920(), 24500.0, True, 0.15) == 24650.0


def test_strikes_without_a_recorded_delta_are_not_candidates() -> None:
    ladder: dict[int, tuple[float, float | None]] = {**LADDER, 200: (2.5, None)}
    assert delta_wing(delta_chain(ladder=ladder), ms920(), 24500.0, False, 0.15) == 24350.0  # 0.20 beats 0.08


@pytest.mark.parametrize("ladder", [
    {50: (12.0, 0.40), 100: (7.0, 0.28), 150: (4.0, 0.20)},  # the band ends before 0.15
    {50: (12.0, 0.12), 100: (7.0, 0.08)},  # the band starts beyond 0.15
])
def test_no_0_15_delta_strike_in_the_band_is_no_data(ladder: dict[int, tuple[float, float | None]]) -> None:
    out = v4.run([delta_chain(ladder=ladder)], F)["sessions"]["S1c"][0]
    assert out["outcome"] == "NO_DATA"
    assert out["why"] == "no data: 0.15-delta call wing not in the recorded band"
    assert v4.run([delta_chain(ladder=ladder)], F)["summary"]["S1c"]["no_data"] == {out["why"]: 1}


def test_flat_day_s1c_is_held_to_the_time_exit_with_costs_in_the_result() -> None:
    out = v4.run([delta_chain()], F)["sessions"]["S1c"][0]
    assert out["outcome"] == "TRADED" and out["exit"] == "TIME_EXIT"
    assert [(s["short"], s["wing"]) for s in out["strikes"]] == [(24500.0, 24700.0), (24500.0, 24300.0)]
    assert out["net"] == -316.0  # crossing the spreads + slippage + 8 charges, as S1b on a flat day
    # R = max loss at expiry from the filled entry: (200 - (2 x 24.70 - 2 x 2.80)) x 65 + 8 charges
    assert out["r"] == pytest.approx((200 - (2 * 24.70 - 2 * 2.80)) * 65 + 8 * 20.0)


def test_a_price_loss_below_the_max_loss_does_not_stop_s1c() -> None:
    # entry mid credit 2 x (25 - 2.5) = 45 -> max loss (200 - 45) = 155 per unit; call side loses 175 - 27.5 = 147.5
    short = lambda m: 25.0 if m < at(11, 0) else 200.0  # noqa: E731
    wing = lambda m: 2.5 if m < at(11, 0) else 30.0  # noqa: E731
    out = v4.run([delta_chain(call_short=short, call_wing_200=wing)], F)["sessions"]["S1c"][0]
    assert out["exit"] == "TIME_EXIT"


def test_a_price_loss_at_the_max_loss_stops_s1c() -> None:
    short = lambda m: 25.0 if m < at(11, 0) else 250.0  # noqa: E731  loss 225 - 57.5 = 167.5 >= 155
    wing = lambda m: 2.5 if m < at(11, 0) else 60.0  # noqa: E731
    out = v4.run([delta_chain(call_short=short, call_wing_200=wing)], F)["sessions"]["S1c"][0]
    assert out["exit"] == "POSITION_STOP" and all(s["closed_at"] == "11:00:00" for s in out["sides"])


def test_the_five_v3_variants_are_unchanged() -> None:
    rise = lambda m: 25.0 if m < at(10, 0) else 31.0  # noqa: E731
    ch = delta_chain(call_short=rise)
    old, new = v3.run([ch], F), v4.run([ch], F)
    assert new["study"] == "tbs.v4" and old["study"] == "tbs.v3"
    assert list(new["sessions"]) == ["S1a", "S1b", "S2a_CALL", "S2a_PUT", "S2b", "S1c"] == list(V4_VARIANTS)
    for name in old["sessions"]:
        assert new["sessions"][name] == old["sessions"][name], name
    assert new["judged_from"] == old["judged_from"] == "2026-12-07"


def test_the_judgement_uses_the_six_variant_bonferroni_interval() -> None:
    assert v4.run([delta_chain()], F)["confidence"] == CONFIDENCE
    xs = [0.3, -0.2, 0.1, 0.5, -0.4, 0.2, 0.0, 0.1]
    lo5, hi5 = v2.boot_interval(xs)
    lo6, hi6 = v2.boot_interval(xs, confidence=CONFIDENCE)
    assert lo6 <= lo5 and hi6 >= hi5  # wider: harder to PASS or FAIL
    assert v2.verdict(xs, CONFIDENCE) == ("INSUFFICIENT", (lo6, hi6))


def test_unknown_s1_wing_rule_is_refused() -> None:
    with pytest.raises(ValueError, match="unknown S1 wing rule"):
        v2.variant_sides(delta_chain(), "S1", "SOMETHING", ms920(), 24510.0)
