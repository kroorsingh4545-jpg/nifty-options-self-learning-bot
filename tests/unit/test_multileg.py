"""Multi-leg cost model (research.multileg): parity with E1's 1-2 leg costing, 4-leg structures, defined risk."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import date

import numpy as np
import pytest

from research.multileg.legs import (
    OptionLeg,
    covered,
    expiry_pnl_extremes,
    iron_butterfly,
    iron_condor,
    long_option,
    margin_estimate,
    max_loss_per_unit,
    value_legs,
    vertical,
)
from research.orb_study.data import BARS, Session
from research.orb_study.options import CREDIT, DEBIT, LONG_ATM, Fills, Leg, Market, Pricer, legs_for, value_trade
from research.orb_study.setups import BREAKOUT, Entry

DAY = date(2024, 3, 5)
LOT = 65


def fills(charge: float = 20.0) -> Fills:
    def quote(mid: float) -> tuple[float, float]:
        half = max(0.05, mid * 0.0025)
        bid = math.floor((mid - half) / 0.05 + 1e-9) * 0.05
        ask = math.ceil((mid + half) / 0.05 - 1e-9) * 0.05
        return round(max(0.05, bid), 2), round(max(ask, 0.10), 2)
    return Fills(quote=quote, charges=lambda side, q, p: charge, slippage=0.05, tick=0.05, lot=LOT)


def pricer(spot: float = 22000.0) -> Pricer:
    c = np.full(BARS, spot)
    s = Session(DAY, c, c, c, c, np.full(BARS, 14.0), 14.0)
    mk = Market(expiry_of=lambda d: date(2024, 3, 7), gap_weights=lambda d, e: [1.0, 1.0],
                overnight_share=lambda d: 0.35)
    return Pricer(s, 29, mk)


def to_option_legs(legs: Sequence[Leg]) -> list[OptionLeg]:
    return [OptionLeg(lg.strike, lg.call, lg.sign) for lg in legs]


@pytest.mark.parametrize("structure", [LONG_ATM, DEBIT, CREDIT])
@pytest.mark.parametrize("direction", [1, -1])
def test_one_and_two_leg_trades_match_the_e1_costing_exactly(structure: str, direction: int) -> None:
    p, f = pricer(), fills()
    e = Entry(BREAKOUT, 15, DAY, 29, direction, 22000.0, 22050.0, 21950.0, 22000.0)
    legs = legs_for(structure, e, p)
    mids0 = [p.value(29, 22000.0, lg.strike, lg.call) for lg in legs]
    mids1 = [p.value(120, 22000.0 + 80 * direction, lg.strike, lg.call) for lg in legs]
    old = value_trade(structure, e, p, f, legs, 120, mids1, "TIME")
    new = value_legs(to_option_legs(legs), mids0, mids1, f, spot=22000.0)
    assert new.net == pytest.approx(old.net, abs=0.011)
    assert new.gross == pytest.approx(old.gross, abs=0.011)
    assert new.entry_cash == pytest.approx(old.entry_cash, abs=0.011)
    assert new.max_loss == pytest.approx(old.max_loss, abs=0.011)
    assert new.margin_est == pytest.approx(old.margin_est, abs=0.011)
    assert new.orders == 2 * len(legs) and new.defined_risk


def test_an_iron_butterfly_pays_eight_orders_and_its_max_loss_is_wing_minus_credit() -> None:
    f = fills(charge=20.0)
    legs = iron_butterfly(22000.0, 100.0)
    mids0 = [80.0, 78.0, 30.0, 29.0]  # short call, short put, long call wing, long put wing
    t = value_legs(legs, mids0, mids0, f, spot=22000.0)
    assert t.orders == 8 and t.charges == pytest.approx(8 * 20.0)
    assert t.entry_cash < 0  # a credit
    credit_per_unit = -t.entry_cash / LOT
    assert t.max_loss == pytest.approx((100.0 - credit_per_unit) * LOT, abs=0.01)
    # flat prices: the result is only the costs (charges + spread + slippage), all negative
    assert t.gross == 0.0 and t.net == pytest.approx(-(t.charges + t.execution), abs=0.011) and t.net < -160
    mid_max_loss = (100.0 - (80.0 + 78.0 - 30.0 - 29.0)) * LOT  # margin is read from the mids, as in E1
    assert t.margin_est == pytest.approx(mid_max_loss + 0.02 * 22000.0 * LOT * 2, abs=0.05)
    assert [lf.leg.sign for lf in t.fills] == [-1, -1, 1, 1]


def test_an_iron_condor_gains_inside_its_short_strikes_and_loses_at_most_its_max_loss() -> None:
    f = fills()
    legs = iron_condor(22200.0, 21800.0, 100.0)
    mids0 = [40.0, 42.0, 15.0, 16.0]
    win = value_legs(legs, mids0, [10.0, 11.0, 2.0, 2.0], f, spot=22000.0)
    worst = value_legs(legs, mids0, [400.0, 0.05, 300.0, 0.05], f, spot=22000.0)  # through the call wing
    assert win.net > 0 > worst.net
    assert -worst.net <= worst.max_loss + worst.charges + worst.execution + 1e-6


def test_max_loss_and_extremes_of_simple_payoffs() -> None:
    # long call bought for 50: loses at most 50, unbounded gain
    lo, hi = expiry_pnl_extremes(long_option(100.0, True), 50.0)
    assert lo == -50.0 and hi == math.inf
    # put credit spread 100/90 for a credit of 3: max loss 7
    assert max_loss_per_unit(vertical(100.0, 90.0, call=False), -3.0) == pytest.approx(7.0)
    # call debit spread 100/110 for 4: max loss 4, max gain 6
    lo, hi = expiry_pnl_extremes(vertical(110.0, 100.0, call=True), 4.0)
    assert (lo, hi) == (pytest.approx(-4.0), pytest.approx(6.0))


def test_naked_and_ratio_shorts_are_undefined_risk_and_not_covered() -> None:
    naked_call = [OptionLeg(100.0, True, -1)]
    assert not covered(naked_call)
    assert max_loss_per_unit(naked_call, -5.0) == math.inf
    assert margin_estimate(naked_call, -5.0, 22000.0, LOT) == math.inf
    naked_put = [OptionLeg(100.0, False, -1)]  # bounded by the strike but still naked
    assert not covered(naked_put) and max_loss_per_unit(naked_put, -5.0) == pytest.approx(95.0)
    ratio = [OptionLeg(100.0, True, -1, lots=2), OptionLeg(110.0, True, 1)]
    assert not covered(ratio) and max_loss_per_unit(ratio, -5.0) == math.inf
    wrong_type = [OptionLeg(100.0, False, -1), OptionLeg(110.0, True, 1)]  # a long call never covers a short put
    assert not covered(wrong_type)
    debit = [OptionLeg(110.0, False, 1), OptionLeg(100.0, False, -1)]  # bear put debit spread: covered
    assert covered(debit) and max_loss_per_unit(debit, 4.0) == pytest.approx(4.0)
    assert covered(iron_butterfly(100.0, 10.0)) and covered(iron_condor(110.0, 90.0, 10.0))
    assert covered(vertical(100.0, 110.0, call=True)) and covered(long_option(100.0, False))


def test_invalid_inputs_are_refused() -> None:
    with pytest.raises(ValueError):
        OptionLeg(100.0, True, 0)
    with pytest.raises(ValueError):
        iron_butterfly(100.0, 0.0)
    with pytest.raises(ValueError):
        iron_condor(90.0, 110.0, 10.0)
    with pytest.raises(ValueError):
        vertical(100.0, 100.0, call=True)
    with pytest.raises(ValueError):
        value_legs(iron_butterfly(100.0, 10.0), [1.0], [1.0], fills(), spot=100.0)
