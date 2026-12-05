"""TBS shadow tbs.v2 (1 lot, rupees and R, five variants) on SYNTHETIC recorded quotes."""

from __future__ import annotations

from datetime import date, time

from research.tbs_shadow.registration_v2 import EVAL_FIRST_SESSION, MIN_SESSIONS
from research.tbs_shadow.simulate import Chain, Q, Series
from research.tbs_shadow.v2 import render, run, run_session, verdict
from tests.unit.test_tbs_shadow import F, Path_, at, flat, fly, s2_chain, to_ms

DAY = date(2026, 11, 18)


def chain_on(day: date, mids: dict[tuple[float, bool], Path_]) -> Chain:
    opts = {}
    for key, mid in mids.items():
        qs = [Q(to_ms(day, time(m // 60, m % 60)), round(x - 0.25, 2), round(x + 0.25, 2))
              for m in range(9 * 60 + 15, 15 * 60 + 31) if (x := mid(m)) is not None]
        opts[key] = Series(qs)
    return Chain(day, day, 1, opts, lambda ms: 24510.0, to_ms)


def fly_mids(short: float = 25.0, wing: float = 12.0) -> dict[tuple[float, bool], Path_]:
    return {(24500.0, True): flat(short), (24500.0, False): flat(short), (24550.0, True): flat(wing),
            (24450.0, False): flat(wing)}


def test_s1a_and_s1b_on_a_flat_day_lose_only_costs_in_rupees_and_r() -> None:
    from tests.unit.test_tbs_shadow import chain
    out = run_session(chain(fly()), F)
    a, b = out["S1a"], out["S1b"]
    assert a["outcome"] == b["outcome"] == "TRADED"
    assert a["net"] == b["net"] == -316.0  # 1 lot, exactly as the v1 descriptive run
    assert a["r"] == 966.0 and b["r"] == 1798.0  # S1a: both stops; S1b: max loss at expiry
    assert a["net_r"] == round(-316.0 / 966.0, 4) and b["net_r"] == round(-316.0 / 1798.0, 4)
    assert a["exit"] == b["exit"] == "TIME_EXIT"


def test_s1b_has_no_side_stop() -> None:
    from tests.unit.test_tbs_shadow import chain
    rise = lambda m: 25.0 if m < at(10, 0) else 31.0  # noqa: E731
    out = run_session(chain(fly(call_short=rise)), F)
    assert out["S1a"]["exit"] == "SIDE_STOP"
    assert out["S1b"]["exit"] == "TIME_EXIT"


def test_s1b_one_stop_for_the_whole_position_at_its_max_loss() -> None:
    from tests.unit.test_tbs_shadow import chain
    short = lambda m: 25.0 if m < at(11, 0) else 60.0  # noqa: E731
    wing = lambda m: 12.0 if m < at(11, 0) else 1.0  # noqa: E731
    out = run_session(chain(fly(short, wing=wing)), F)["S1b"]
    assert out["exit"] == "POSITION_STOP" and out["net"] <= -out["r"]
    assert all(s["closed_at"] == "11:00:00" for s in out["sides"])


def test_no_budget_gate_a_rich_fly_is_still_traded_at_one_lot() -> None:
    from tests.unit.test_tbs_shadow import chain
    out = run_session(chain(fly(short_mid=40.0, wing_mid=20.0)), F)
    assert out["S1a"]["outcome"] == "TRADED" and out["S1a"]["r"] > 1000  # v1 called this NO_TRADE_RISK


def test_s2_one_side_needs_only_its_own_side() -> None:
    ch = s2_chain(call_deltas={24750: 0.16, 24800: 0.12}, put_deltas={24300: -0.30})
    out = run_session(ch, F)
    assert out["S2a_CALL"]["outcome"] == "TRADED"
    assert [s["type"] for s in out["S2a_CALL"]["strikes"]] == ["CE"]
    assert out["S2a_PUT"]["outcome"] == "NO_DATA" and out["S2b"]["outcome"] == "NO_DATA"


def test_s2b_trades_both_sides_as_one_trade() -> None:
    ch = s2_chain(call_deltas={24750: 0.16, 24800: 0.12}, put_deltas={24300: -0.15, 24250: -0.10})
    out = run_session(ch, F)["S2b"]
    assert out["outcome"] == "TRADED" and [s["type"] for s in out["strikes"]] == ["CE", "PE"]
    assert out["r"] > 0 and out["net_r"] == round(out["net"] / out["r"], 4)


def test_only_sessions_from_the_first_unseen_session_are_judged() -> None:
    seen = chain_on(date(2026, 12, 4), fly_mids())
    new = chain_on(EVAL_FIRST_SESSION, fly_mids())
    rep = run([seen, new], F)
    rows = rep["sessions"]["S1a"]
    assert [r["judged"] for r in rows] == [False, True]
    s = rep["summary"]["S1a"]
    assert s["seen"]["n"] == 1 and s["judged"]["n"] == 1 and s["verdict"] == "INSUFFICIENT"
    assert rep["shadow_only"] is True and rep["lots"] == 1
    assert any("SEEN" in ln for ln in render(rep))


def test_the_verdict_rule() -> None:
    assert verdict([0.1] * (MIN_SESSIONS - 1))[0] == "INSUFFICIENT"
    assert verdict([0.1, 0.2] * (MIN_SESSIONS // 2))[0] == "PASS"
    assert verdict([-0.1, -0.2] * (MIN_SESSIONS // 2))[0] == "FAIL"
    assert verdict([-1.0, 1.0] * (MIN_SESSIONS // 2))[0] == "UNCLEAR"
    lo, hi = verdict([0.1, 0.2] * (MIN_SESSIONS // 2))[1]  # type: ignore[misc]
    assert 0.1 <= lo <= 0.15 <= hi <= 0.2
