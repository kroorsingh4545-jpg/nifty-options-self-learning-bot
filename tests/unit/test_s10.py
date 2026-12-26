"""Study S10: sizer / guard / exit parity with the bot and the earlier studies, R1-R5 mechanics, statistics,
the verdict rule and the registration (synthetic data only)."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import date, datetime, time, timedelta
from pathlib import Path

import numpy as np
import pytest

from broker.charges import ChargeCalculator
from config.loader import load_config
from core.clock import IST
from core.enums import TradingMode
from research.orb_study.data import BARS, Session
from research.orb_study.options import Fills, Market, Pricer, our_exit_long
from research.orb_study.setups import BREAKOUT, Entry
from research.s10 import registration as reg
from research.s10.engine import Candidate, Limits, Outcome, Policy, Trade, breakeven_level, identical, run, size_qty
from research.s10.exits import BREAKEVEN_STOP, prepare, resim_quotes, walk_estimated
from research.s10.stats import FAIL, NO_EFFECT, PASS, bootstrap_ci, max_drawdown, summarize, verdict
from research.shadow.rules import TradeRules, levels
from research.shadow.simulate import Quote, simulate
from risk.daily_loss_guard import DailyLossGuard
from risk.position_sizer import size_position
from tests.fakes import FakeWallClock

DAY = date(2024, 3, 5)  # a Tuesday; expiry Thursday 2024-03-07
CHARGES = ChargeCalculator()
COST = CHARGES.round_trip
PROJECT_ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------- synthetic market (as test_orb_study)
def session(closes: Sequence[float], *, day: date = DAY, vix: float = 14.0) -> Session:
    c = np.full(BARS, np.nan)
    c[:len(closes)] = closes
    o = np.concatenate([[c[0]], c[:-1]])
    h, lo = np.maximum(o, c), np.minimum(o, c)
    return Session(day, o, h, lo, c, np.where(np.isfinite(c), vix, np.nan), vix)


def path(head: Sequence[float], fill: float) -> list[float]:
    return list(head) + [fill] * (BARS - len(head))


def market(expiry: date = date(2024, 3, 7)) -> Market:
    def gaps(day: date, exp: date) -> list[float]:
        return [1.0] * max((exp - day).days, 0)
    return Market(expiry_of=lambda d: expiry if d <= expiry else None, gap_weights=gaps,
                  overnight_share=lambda d: 0.35)


def fills(lot: int = 65) -> Fills:
    def quote(mid: float) -> tuple[float, float]:
        half = max(0.05, mid * 0.0025)
        bid = math.floor((mid - half) / 0.05 + 1e-9) * 0.05
        ask = math.ceil((mid + half) / 0.05 - 1e-9) * 0.05
        return round(max(0.05, bid), 2), round(max(ask, 0.10), 2)
    return Fills(quote=quote, charges=lambda side, q, p: 20.0, slippage=0.05, tick=0.05, lot=lot)


def rules(**kw: object) -> TradeRules:
    base: dict[str, object] = dict(stop_mode="PREMIUM_PERCENT", stop_value=25, target_mode="R_MULTIPLE",
                                   target_value=2.0, trailing_enabled=True, trailing_mode="R_MULTIPLE",
                                   trailing_activation=1.0, trailing_step=0.5, min_premium=0.0, max_premium=None)
    base.update(kw)
    return TradeRules(**base)  # type: ignore[arg-type]


def entry(spot: float = 22000.0, direction: int = 1, m: int = 29) -> Entry:
    return Entry(BREAKOUT, 15, DAY, m, direction, spot, spot + 50, spot - 50, spot)


# ---------------------------------------------------------------- sizer and guard parity with the bot
@pytest.mark.parametrize("entry_price", [41.0, 89.95, 92.5, 150.0, 183.0, 184.5, 260.0, 399.0])
@pytest.mark.parametrize("budget", [0.0, 700.0, 1500.0, 2000.0, 2999.0, 3000.0])
def test_size_qty_matches_the_bots_position_sizer(entry_price: float, budget: float) -> None:
    stop = math.ceil(entry_price * 0.75 / 0.05 - 1e-9) * 0.05
    bot = size_position(entry_price=entry_price, stop_price=stop, lot_size=65, risk_budget=budget,
                        available_margin=100000, exit_slippage=0.05, cost_fn=COST)
    qty, risk = size_qty(entry=entry_price, stop=stop, lot=65, budget=budget, capital=100000, exit_slip=0.05,
                         cost_fn=COST)
    assert (qty, risk) == (bot.quantity, bot.risk_amount if bot.quantity else 0.0)


def test_half_budget_often_means_zero_lots_with_a_25_percent_stop() -> None:
    """The registration's warning: at Rs 1,500 premiums above about Rs 90 give 0 lots of 65."""
    def q(p: float, b: float) -> int:
        return size_qty(entry=p, stop=math.ceil(p * 0.75 / 0.05 - 1e-9) * 0.05, lot=65, budget=b, capital=100000,
                        exit_slip=0.05, cost_fn=COST)[0]
    assert q(80.0, 1500) == 65 and q(100.0, 1500) == 0
    assert q(170.0, 3000) == 65 and q(190.0, 3000) == 0


def test_day_rules_match_the_bots_daily_loss_guard() -> None:
    """Same closes into the bot's guard and the S10 engine: same refusals and the same loss room."""
    cfg = load_config(use_default_env_file=False)
    wall = FakeWallClock(datetime(2026, 11, 3, 9, 30, tzinfo=IST))
    g = DailyLossGuard(cfg.risk, {s: x.risk for s, x in cfg.strategies.strategies.items()}, mode=TradingMode.PAPER,
                       now_fn=wall)
    t0 = datetime(2026, 11, 3, 9, 30, tzinfo=IST)
    seen: list[float] = []

    def cand(k: int, minutes: int, net: float) -> Candidate:
        def size(b: float) -> tuple[int, float]:
            seen.append(round(b, 2))
            return (65, 500.0) if b >= 500 else (0, 0.0)
        at = t0 + timedelta(minutes=minutes)

        def outcome(q: int) -> Outcome:
            return Outcome(at + timedelta(minutes=5), net, "X")
        return Candidate(f"k{k}", "orb_options", at.date(), at, size, outcome)

    # loss -1,200 at 09:35; at 09:45 still cooling down (guard agrees); 09:51 allowed; three losses -> pause
    cs = [cand(0, 0, -1200), cand(1, 15, 100), cand(2, 21, -1300), cand(3, 41, -1400), cand(4, 61, 50)]
    res = run(cs, Policy("CURRENT"), Limits())
    assert [t.key for t in res.trades] == ["k0", "k2", "k3"]
    assert res.refused == {"COOLDOWN_AFTER_LOSS": 1, "PAUSED_CONSECUTIVE_LOSSES": 1}
    g.record_entry("orb_options")
    wall.now = t0 + timedelta(minutes=5)
    g.record_trade_close("orb_options", -1200)
    wall.now = t0 + timedelta(minutes=15)
    assert not g.can_enter("orb_options")[0]
    wall.now = t0 + timedelta(minutes=21)
    assert g.can_enter("orb_options")[0]
    assert seen[1] == pytest.approx(g.remaining_risk_budget("orb_options", open_risk={}))
    for minutes, net in ((26, -1300), (46, -1400)):
        g.record_entry("orb_options")
        wall.now = t0 + timedelta(minutes=minutes)
        g.record_trade_close("orb_options", net)
    wall.now = t0 + timedelta(minutes=61)
    ok, why = g.can_enter("orb_options")
    assert not ok and any("consecutive" in w for w in why)


# ---------------------------------------------------------------- R1 break-even price and exits
def test_breakeven_level_is_the_lowest_tick_that_nets_zero() -> None:
    f = fills()
    def chg(q: int, b: float, s: float) -> float:
        return f.charges("BUY", q, b) + f.charges("SELL", q, s)
    lvl = breakeven_level(120.35, 65, f.sell, chg, 0.05)
    net = (f.sell(lvl) - 120.35) * 65 - chg(65, 120.35, f.sell(lvl))
    below = (f.sell(lvl - 0.05) - 120.35) * 65 - chg(65, 120.35, f.sell(lvl - 0.05))
    assert net >= 0 > below and lvl > 120.35


@pytest.mark.parametrize("closes", [
    [22000.0] * 30,  # square-off
    [22000.0] * 30 + [21850.0],  # stop, gapped through
    [22000.0] * 30 + [22400.0],  # target
    [22000.0] * 30 + [22000.0 + 4 * k for k in range(1, 21)] + [22080.0 - 6 * k for k in range(1, 30)],  # trail
])
def test_walk_without_breakeven_is_our_exit_long(closes: list[float]) -> None:
    f, mk, r = fills(), market(), rules(target_value=10.0 if len(closes) > 40 else 2.0)
    s = session(path(closes, closes[-1]))
    e = entry()
    p = Pricer(s, 29, mk)
    ref = our_exit_long(s, e, p, f, r)
    prep = prepare(e, p, f, r)
    assert not isinstance(ref, str) and not isinstance(prep, str)
    t, armed = walk_estimated(s, e, p, f, r, prep, 65)
    assert (t.net, t.exit_m, t.exit_reason) == (ref.net, ref.exit_m, ref.exit_reason) and not armed
    t2, _ = walk_estimated(s, e, p, f, r, prep, 130)  # two lots: twice the money, the same flat charges
    assert t2.net + 40 == pytest.approx(2 * (t.net + 40), abs=0.02)


def test_breakeven_stop_turns_a_round_trip_into_a_scratch() -> None:
    f, mk, r = fills(), market(), rules(target_value=10.0)
    closes = [22000.0] * 30 + [22030.0, 22035.0, 21850.0]  # +8 % on the option (trail not active), then a fall
    s = session(path(closes, 21850.0))
    e, p = entry(), Pricer(s, 29, mk)
    prep = prepare(e, p, f, r)
    assert not isinstance(prep, str)
    base, armed0 = walk_estimated(s, e, p, f, r, prep, 65)
    r1, armed = walk_estimated(s, e, p, f, r, prep, 65, be_trigger=reg.BREAKEVEN_TRIGGER)
    assert base.exit_reason == "STOP_LOSS" and base.net < -1000 and not armed0
    assert armed and r1.exit_reason == BREAKEVEN_STOP and r1.net >= -1e-6 and r1.exit_m == 32
    # never reaching +8 %: R1 changes nothing
    small = session(path([22000.0] * 30 + [22010.0, 21850.0], 21850.0))
    ps = Pricer(small, 29, mk)
    prep_s = prepare(e, ps, f, r)
    assert not isinstance(prep_s, str)
    a, _ = walk_estimated(small, e, ps, f, r, prep_s, 65)
    b, armed_s = walk_estimated(small, e, ps, f, r, prep_s, 65, be_trigger=reg.BREAKEVEN_TRIGGER)
    assert (a.net, a.exit_reason) == (b.net, b.exit_reason) and not armed_s


def _quotes(ltps: Sequence[float], start: datetime) -> list[Quote]:
    return [Quote(start + timedelta(seconds=5 * i), start + timedelta(seconds=5 * i), x, round(x - 0.05, 2),
                  round(x + 0.05, 2)) for i, x in enumerate(ltps)]


@pytest.mark.parametrize("ltps", [
    [100.0] * 5 + [90.0, 80.0, 74.0, 70.0],  # stop
    [100.0] * 5 + [120.0, 140.0, 160.0],  # target
    [100.0] * 5 + [110.0, 135.0, 140.0, 120.0, 100.0],  # trailing stop
])
def test_resim_without_breakeven_is_the_shadow_harness(ltps: list[float]) -> None:
    r = rules()
    start = datetime(2026, 11, 20, 10, 0, tzinfo=IST)
    qs = _quotes(ltps, start)
    sim = simulate(start, qs, r, lot_size=65, cost_fn=COST)
    assert sim.status == "FILLED" and sim.entry_ref is not None and sim.stop is not None
    lv = levels(sim.entry_ref, r)
    assert lv is not None and sim.entry_time is not None and sim.entry_price is not None
    x = resim_quotes(qs, sim.entry_time, sim.entry_price, lv, r, 65, COST)
    assert x is not None and (x.exit_time, x.exit_price, x.reason) == (sim.exit_time, sim.exit_price,
                                                                       sim.exit_reason)


def test_resim_square_off_and_breakeven_on_quotes() -> None:
    r = rules()
    start = datetime(2026, 11, 20, 15, 9, 40, tzinfo=IST)
    qs = _quotes([100.0] * 5 + [101.0] * 10, start)
    sim = simulate(start, qs, r, lot_size=65, cost_fn=COST)
    lv = levels(100.05, r)
    assert lv is not None and sim.entry_time is not None and sim.entry_price is not None
    x = resim_quotes(qs, sim.entry_time, sim.entry_price, lv, r, 65, COST)
    assert x is not None and x.reason == sim.exit_reason == "SQUARE_OFF" and x.exit_time == sim.exit_time
    up_down = _quotes([100.0] * 3 + [105.0, 109.0, 104.0, 99.0, 90.0], datetime(2026, 11, 20, 10, 0, tzinfo=IST))
    sim = simulate(up_down[0].received, up_down, r, lot_size=65, cost_fn=COST)
    assert sim.entry_ref is not None and sim.entry_time is not None and sim.entry_price is not None
    lv = levels(sim.entry_ref, r)
    assert lv is not None
    be = resim_quotes(up_down, sim.entry_time, sim.entry_price, lv, r, 65, COST, be_trigger=1.08)
    assert be is not None and be.armed and be.reason == BREAKEVEN_STOP
    assert be.exit_time < (sim.exit_time or datetime.max.replace(tzinfo=IST))


# ---------------------------------------------------------------- day engine: R2, R3, loss room
T0 = datetime(2024, 3, 5, 10, 0)


def c(key: str, sid: str, minutes: float, net: float, hold: float = 5, *, day: date = DAY, lots_per_1000: bool = False
      ) -> Candidate:
    at = datetime.combine(day, T0.time()) + timedelta(minutes=minutes)

    def size(b: float) -> tuple[int, float]:
        if lots_per_1000:
            lots = int(b // 1000)
            return (65 * lots, 1000.0 * lots) if lots else (0, 0.0)
        return (65, 1000.0) if b >= 1000 else (0, 0.0)

    def outcome(q: int) -> Outcome:
        return Outcome(at + timedelta(minutes=hold), net * q / 65, "X")

    return Candidate(key, sid, day, at, size, outcome)


R2P = Policy("R2", bot_max_entries=2, bot_losses_in_a_row=2)


def test_r2_counts_entries_over_both_strategies() -> None:
    cs = [c("a", "orb_options", 0, 100), c("b", "vwap_ema", 30, 100), c("d", "vwap_ema", 60, 100)]
    assert len(run(cs, Policy("CURRENT"), Limits()).trades) == 3
    r2 = run(cs, R2P, Limits())
    assert [t.key for t in r2.trades] == ["a", "b"] and r2.refused == {"R2_TWO_ENTRIES_A_DAY": 1}


def test_r2_stop_after_losses_in_a_row_and_the_cross_day_version() -> None:
    stop_only = Policy("x", bot_losses_in_a_row=2)
    cs = [c("a", "orb_options", 0, -100), c("b", "vwap_ema", 30, -100), c("d", "vwap_ema", 60, 100)]
    res = run(cs, stop_only, Limits())
    assert [t.key for t in res.trades] == ["a", "b"] and res.refused == {"R2_STOP_AFTER_LOSSES_IN_A_ROW": 1}
    d2 = DAY + timedelta(days=1)
    days = [c("a", "orb_options", 0, 100), c("b", "orb_options", 30, -100),
            c("d", "vwap_ema", 0, -100, day=d2), c("e", "vwap_ema", 30, 100, day=d2)]
    within = run(days, R2P, Limits())
    assert [t.key for t in within.trades] == ["a", "b", "d", "e"]  # the count resets each day
    cross = run(days, Policy("x", bot_max_entries=2, bot_losses_in_a_row=2, streak_across_days=True), Limits())
    assert [t.key for t in cross.trades] == ["a", "b", "d"] and cross.counts["r2_stop_refused"] == 1


def test_r3_halves_the_second_trade_only_after_a_closed_win() -> None:
    p3 = Policy("R3", half_after_first_win=True)
    win_then = [c("a", "orb_options", 0, 300, lots_per_1000=True), c("b", "orb_options", 30, -650,
                                                                      lots_per_1000=True)]
    base = run(win_then, Policy("CURRENT"), Limits())
    r3 = run(win_then, p3, Limits())
    assert [t.qty for t in base.trades] == [195, 195]  # Rs 3,000 budget, Rs 1,000 a lot
    assert [t.qty for t in r3.trades] == [195, 65] and r3.counts["halved"] == 1  # Rs 1,500 -> 1 lot
    exact = run(win_then, Policy("x", half_after_first_win=True, half_exact=True), Limits())
    assert exact.trades[1].qty == pytest.approx(97.5) and exact.trades[1].net == pytest.approx(-0.5 * 3 * 650)
    still_open = [c("a", "orb_options", 0, 300, hold=60, lots_per_1000=True),
                  c("b", "orb_options", 30, 100, lots_per_1000=True)]
    open_run = run(still_open, p3, Limits())  # first not closed yet: full budget (less its open stop risk)
    assert [t.qty for t in open_run.trades] == [195, 130] and open_run.counts["halved"] == 0
    loss_first = [c("a", "orb_options", 0, -10), c("b", "orb_options", 30, 100)]
    assert run(loss_first, p3, Limits()).counts["halved"] == 0
    zero = run(win_then, p3, Limits(risk_per_trade=1500))  # half of 1,500 < 1,000 a lot: refused
    assert zero.refused == {"SIZE_ZERO_HALF_BUDGET": 1}


def test_loss_room_limits_the_budget_and_the_daily_loss_limit_blocks() -> None:
    cs = [c("a", "orb_options", 0, -4200 * 65 / 65), c("b", "orb_options", 30, 100)]
    res = run(cs, Policy("CURRENT"), Limits())
    assert res.refused == {"SIZE_ZERO": 1}  # room 5,000 - 4,200 = 800 < 1,000 a lot
    big = [c("a", "orb_options", 0, -5000), c("b", "orb_options", 30, 100)]
    assert run(big, Policy("CURRENT"), Limits()).refused == {"STRATEGY_DAILY_LOSS_LIMIT": 1}
    opened = [c("a", "orb_options", 0, 100, hold=90, lots_per_1000=True),
              c("b", "orb_options", 30, 100, lots_per_1000=True)]
    res = run(opened, Policy("CURRENT"), Limits())  # open risk 3,000 counts as lost: room 2,000
    assert [t.qty for t in res.trades] == [195, 130]


def test_identical_and_pre_refused_candidates() -> None:
    cs = [c("a", "orb_options", 0, 100)]
    a, b = run(cs, Policy("CURRENT"), Limits()), run(cs, R2P, Limits())
    assert identical(a.trades, b.trades)
    pre = Candidate("z", "orb_options", DAY, T0, cs[0].size, cs[0].outcome, refusal="R5A_EXPIRY_DAY")
    assert run([pre], Policy("CURRENT"), Limits()).refused == {"R5A_EXPIRY_DAY": 1}


# ---------------------------------------------------------------- statistics and verdict
def tr(day: int, net: float, risk: float = 1000.0, minute: int = 0) -> Trade:
    d = date(2024, 1, day)
    at = datetime(2024, 1, day, 10, minute)
    return Trade(f"{day}-{minute}", "orb_options", d, at, at + timedelta(minutes=5), 65, risk, net, "X")


def test_max_drawdown_and_bootstrap() -> None:
    ts = [tr(1, 500), tr(2, -800), tr(3, -400), tr(4, 1000), tr(5, -1500)]
    assert max_drawdown(ts) == 1700.0  # peak 500 (day 1), trough -1,200 (day 5)
    flat = [tr(d, 500) for d in range(1, 11)]
    assert bootstrap_ci(flat, draws=200, seed=1, level=0.99) == (0.5, 0.5)
    mixed = [tr(d, 1000 if d % 2 else -500) for d in range(1, 21)]
    lo, hi = bootstrap_ci(mixed, draws=2000, seed=reg.BOOTSTRAP_SEED, level=0.99)
    assert lo is not None and hi is not None and lo < 0.25 < hi
    assert bootstrap_ci(mixed, draws=2000, seed=reg.BOOTSTRAP_SEED, level=0.99) == (lo, hi)  # seeded
    s = summarize(mixed, draws=500, seed=1, level=0.99)
    assert s["trades"] == 20 and s["win_rate"] == 0.5 and s["mean_r"] == 0.25 and s["total_net"] == 5000


def test_verdict_rule() -> None:
    base = {"mean_r": -0.2, "ci_low": -0.4, "max_drawdown": 10000.0}
    assert verdict({"mean_r": 0.3, "ci_low": 0.01, "max_drawdown": 20000.0}, base, same_trades=False,
                   dd_share_max=0.7)["verdict"] == PASS  # (a)
    v = verdict({"mean_r": -0.2, "ci_low": -0.5, "max_drawdown": 7000.0}, base, same_trades=False, dd_share_max=0.7)
    assert v["verdict"] == PASS and v["b"] and not v["a"]  # (b): DD -30 %, mean R equal
    assert verdict({"mean_r": -0.21, "ci_low": -0.5, "max_drawdown": 5000.0}, base, same_trades=False,
                   dd_share_max=0.7)["verdict"] == FAIL  # mean R worse
    assert verdict({"mean_r": -0.1, "ci_low": -0.3, "max_drawdown": 7100.0}, base, same_trades=False,
                   dd_share_max=0.7)["verdict"] == FAIL  # DD only -29 %
    assert verdict({"mean_r": 9.0, "ci_low": 1.0, "max_drawdown": 0.0}, base, same_trades=True,
                   dd_share_max=0.7)["verdict"] == NO_EFFECT


# ---------------------------------------------------------------- session rule
def test_stray_bars_outside_the_session_are_ignored_before_the_session_rule() -> None:
    from research.orb_study.data import exclusion_reason
    from research.s10.data import clip_to_session

    full = {(datetime(2022, 4, 1, 9, 15) + timedelta(minutes=k)).time(): (1.0, 1.0, 1.0, 1.0) for k in range(375)}
    with_strays = {time(9, 7): (1.0, 1.0, 1.0, 1.0), **full, time(15, 59): (1.0, 1.0, 1.0, 1.0)}
    assert exclusion_reason(with_strays, min_bars=370) is not None  # E1's check alone would drop the day
    assert clip_to_session(with_strays) == full and exclusion_reason(clip_to_session(with_strays), min_bars=370) is None
    short = {t: b for t, b in full.items() if t <= time(12, 29)}  # a special short session stays excluded
    assert exclusion_reason(clip_to_session(short), min_bars=370) is not None


# ---------------------------------------------------------------- registration
def test_design_values_match_the_preregistration() -> None:
    text = (PROJECT_ROOT / reg.PREREG_FILE).read_text(encoding="utf-8")
    for needle in ("entry price x 1.08", "at most 2 entries a day", "2 losses in a row", "Rs 1,500", "10,000 draws",
                   "seed 20261226", "0.5 % .. 99.5 %", "at most 70 %", "Lot size **65**", "s10.v1",
                   "2022-01-03 .. 2025-12-31", "**not used**"):
        assert needle in text, needle
    assert (reg.BREAKEVEN_TRIGGER, reg.R2_MAX_ENTRIES, reg.R2_LOSSES_IN_A_ROW, reg.R3_BUDGET_SHARE) == (1.08, 2, 2, 0.5)
    assert (reg.BOOTSTRAP_DRAWS, reg.BOOTSTRAP_SEED, reg.CI_LEVEL, reg.DD_SHARE_MAX) == (10_000, 20261226, 0.99, 0.70)
    assert reg.LOT_SIZE == 65 and reg.VERSION == "s10.v1"
    assert date(2022, 1, 1) == reg.VERDICT_FROM and date(2025, 12, 31) == reg.VERDICT_TO
    assert reg.AFTER_S9_FROM > reg.S9_TEST_TO == date(2026, 12, 17)

