"""Multi-leg option structures and their costs, for research estimates (pure).

Generalises the 1- and 2-leg costing of ORB study E1
(``research.orb_study.options.value_trade``) to any number of legs without
changing that pre-registered code: ``tests/unit/test_multileg.py`` checks that
both give the same result on 1- and 2-leg trades.

* Every leg is one order to open and one to close: an iron butterfly or
  condor is 4 orders each way, 8 per round trip, each charged by the cost
  model (brokerage once per order, STT, exchange, SEBI, stamp, GST) and filled
  across the modelled spread plus slippage (``Fills``).
* Max loss is read from the payoff at expiry, which is piecewise linear in the
  index: checking 0, every strike and the slope beyond the highest strike is
  exact. A structure whose loss has no bound (more short than long calls far
  out) is reported as undefined risk, never as a number.
* ``covered`` is the project's defined-risk rule: every short lot is paired
  with its own long lot of the same type and expiry (no naked short option).
* The margin figure is ROUGH (a net debit: the debit; a net credit: max loss
  + a 2 % exposure margin on each short leg's notional), not SPAN; the
  broker's margin is never queried here.

Nothing here can place an order; quantities are lots of ``Fills.lot``.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from research.orb_study.options import Fills

EXPOSURE_MARGIN_SHARE = 0.02


@dataclass(frozen=True)
class OptionLeg:
    strike: float
    call: bool
    sign: int  # +1 long, -1 short
    lots: int = 1

    def __post_init__(self) -> None:
        if self.sign not in (1, -1) or self.lots < 1 or self.strike <= 0:
            raise ValueError(f"invalid leg {self}")

    def payoff(self, spot: float) -> float:
        """Value per unit (one lot = ``Fills.lot`` units) at expiry, signed."""
        intrinsic = max(spot - self.strike, 0.0) if self.call else max(self.strike - spot, 0.0)
        return self.sign * self.lots * intrinsic


# ---------------------------------------------------------------------- #
# Structures (all 1:1, one expiry)
# ---------------------------------------------------------------------- #
def long_option(strike: float, call: bool) -> list[OptionLeg]:
    return [OptionLeg(strike, call, 1)]


def vertical(short_strike: float, long_strike: float, call: bool) -> list[OptionLeg]:
    """A vertical spread: credit when the short leg is nearer the money, debit otherwise."""
    if short_strike == long_strike:
        raise ValueError("a vertical needs two different strikes")
    return [OptionLeg(short_strike, call, -1), OptionLeg(long_strike, call, 1)]


def iron_butterfly(atm: float, wing: float) -> list[OptionLeg]:
    """Short ATM call and put, long call ``wing`` above and long put ``wing`` below."""
    if wing <= 0:
        raise ValueError("wing must be positive")
    return [OptionLeg(atm, True, -1), OptionLeg(atm, False, -1), OptionLeg(atm + wing, True, 1),
            OptionLeg(atm - wing, False, 1)]


def iron_condor(short_call: float, short_put: float, wing: float) -> list[OptionLeg]:
    """Short OTM call and put, each protected ``wing`` further out."""
    if wing <= 0 or short_put >= short_call:
        raise ValueError("need short put < short call and a positive wing")
    return [OptionLeg(short_call, True, -1), OptionLeg(short_put, False, -1), OptionLeg(short_call + wing, True, 1),
            OptionLeg(short_put - wing, False, 1)]


# ---------------------------------------------------------------------- #
# Risk at expiry
# ---------------------------------------------------------------------- #
def covered(legs: Sequence[OptionLeg]) -> bool:
    """Every short lot is paired with its own long lot of the same type (one expiry): the loss is then bounded
    by the strike gap whatever the strikes (a credit spread's wing further out, a debit spread's long leg nearer
    the money). A short with no long of its type is naked, even a put whose loss stops at its strike."""
    for call in (True, False):
        shorts = sum(lg.lots for lg in legs if lg.call is call and lg.sign < 0)
        longs = sum(lg.lots for lg in legs if lg.call is call and lg.sign > 0)
        if shorts > longs:
            return False
    return True


def call_slope_beyond(legs: Sequence[OptionLeg]) -> int:
    """d payoff / d spot above the highest strike, in lots (negative = loss without bound)."""
    return sum(lg.sign * lg.lots for lg in legs if lg.call)


def expiry_pnl_extremes(legs: Sequence[OptionLeg], entry_cash: float) -> tuple[float, float]:
    """(lowest, highest) P&L per unit at expiry over all index levels, after ``entry_cash`` (per unit, + paid,
    - received). The highest is ``inf`` when long calls are left over far out; the lowest is ``-inf`` when short
    calls are."""
    points = [0.0, *sorted({lg.strike for lg in legs})]
    values = [sum(lg.payoff(s) for lg in legs) - entry_cash for s in points]
    slope = call_slope_beyond(legs)
    lo, hi = min(values), max(values)
    if slope < 0:
        lo = -math.inf
    elif slope > 0:
        hi = math.inf
    return lo, hi


def max_loss_per_unit(legs: Sequence[OptionLeg], entry_cash: float) -> float:
    """Worst P&L at expiry as a positive loss per unit (0 if it cannot lose); ``inf`` = undefined risk."""
    lo, _ = expiry_pnl_extremes(legs, entry_cash)
    return max(0.0, -lo)


def margin_estimate(legs: Sequence[OptionLeg], entry_cash_per_unit: float, spot: float, lot: int) -> float:
    """ROUGH capital per structure from the entry MIDS (as E1): a net debit (no short leg, or a debit spread) ->
    the debit; a net credit -> max loss + 2 % exposure margin on each short lot's notional. Not SPAN; ``inf`` for
    undefined risk."""
    if max_loss_per_unit(legs, entry_cash_per_unit) == math.inf:
        return math.inf
    shorts = sum(lg.lots for lg in legs if lg.sign < 0)
    if not shorts or entry_cash_per_unit >= 0:
        return max(entry_cash_per_unit, 0.0) * lot
    return max_loss_per_unit(legs, entry_cash_per_unit) * lot + EXPOSURE_MARGIN_SHARE * spot * lot * shorts


# ---------------------------------------------------------------------- #
# Costed trade
# ---------------------------------------------------------------------- #
@dataclass(frozen=True)
class LegFill:
    leg: OptionLeg
    entry_mid: float
    exit_mid: float
    entry_price: float
    exit_price: float
    charges: float  # both orders of this leg


@dataclass(frozen=True)
class MultiLegTrade:
    legs: tuple[OptionLeg, ...]
    orders: int  # every leg opened and closed
    net: float  # rupees after every cost
    gross: float  # at mid prices, before any cost
    charges: float
    execution: float  # spread + slippage paid vs the mids
    entry_cash: float  # rupees paid (+) or received (-) at entry, after fills
    max_loss: float  # rupees at expiry from the filled entry (inf = undefined risk)
    margin_est: float
    defined_risk: bool
    fills: tuple[LegFill, ...]
    info: dict[str, Any] = field(default_factory=dict)

    @property
    def costs(self) -> float:
        return round(self.gross - self.net, 2)


def value_legs(legs: Sequence[OptionLeg], entry_mids: Sequence[float], exit_mids: Sequence[float], f: Fills, *,
               spot: float, info: dict[str, Any] | None = None) -> MultiLegTrade:
    """Open every leg at its entry mid and close it at its exit mid through ``f`` (buy at ask + slippage, sell at
    bid - slippage, charges per order). Rupees for the whole structure (``lots`` x ``f.lot`` units per leg)."""
    if not legs or not len(legs) == len(entry_mids) == len(exit_mids):
        raise ValueError("one entry and one exit mid per leg")
    lot = f.lot
    out: list[LegFill] = []
    cash = gross = charges = entry_cash = 0.0
    for lg, m0, m1 in zip(legs, entry_mids, exit_mids, strict=True):
        qty = lg.lots * lot
        if lg.sign > 0:
            p0, p1 = f.buy(m0), f.sell(m1)
            ch = f.charges("BUY", qty, p0) + f.charges("SELL", qty, p1)
            cash += (p1 - p0) * qty
            entry_cash += p0 * qty
        else:
            p0, p1 = f.sell(m0), f.buy(m1)
            ch = f.charges("SELL", qty, p0) + f.charges("BUY", qty, p1)
            cash += (p0 - p1) * qty
            entry_cash -= p0 * qty
        charges += ch
        gross += lg.sign * (m1 - m0) * qty
        out.append(LegFill(lg, round(m0, 2), round(m1, 2), p0, p1, round(ch, 2)))
    net = cash - charges
    units = lot  # payoff functions are per unit of a 1-lot leg; lots are inside OptionLeg.payoff
    entry_per_unit = entry_cash / units
    max_loss = max_loss_per_unit(legs, entry_per_unit) * units
    mid_cash_per_unit = sum(lg.sign * lg.lots * m0 for lg, m0 in zip(legs, entry_mids, strict=True))
    return MultiLegTrade(tuple(legs), 2 * len(legs), round(net, 2), round(gross, 2), round(charges, 2),
                         round(gross - net - charges, 2), round(entry_cash, 2),
                         round(max_loss, 2) if math.isfinite(max_loss) else math.inf,
                         round(margin_estimate(legs, mid_cash_per_unit, spot, lot), 2), covered(legs), tuple(out),
                         dict(info or {}))


__all__ = ["EXPOSURE_MARGIN_SHARE", "LegFill", "MultiLegTrade", "OptionLeg", "call_slope_beyond", "covered",
           "expiry_pnl_extremes", "iron_butterfly", "iron_condor", "long_option", "margin_estimate",
           "max_loss_per_unit", "value_legs", "vertical"]
