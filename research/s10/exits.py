"""S10 exits (pure): the bot's premium exit with an optional R1 break-even stop.

* ``prepare`` + ``walk_estimated``: history, ESTIMATED prices. With ``be_trigger=None`` this is exactly
  ``research.orb_study.options.our_exit_long`` for any quantity (parity test).
* ``resim_quotes``: the shadow outcomes, recorded quotes. The exit loop of ``research.shadow.simulate.simulate``
  (trail first, then the trigger on the last price, square-off; stops at the worse of bid and last, minus
  slippage) without the bid-depth wait, with the same optional break-even stop.

R1 (pre-registered): once the price reaches ``be_trigger`` x the entry fill, the stop moves up to the
break-even price (``engine.breakeven_level``), effective from the next bar / quote; the stop only moves up.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime

from research.orb_study.data import SQUARE_OFF_BAR, Session
from research.orb_study.options import LONG_ATM, Fills, Leg, OptTrade, Pricer, value_trade
from research.orb_study.setups import Entry
from research.s10.engine import CostFn, breakeven_level
from research.shadow.rules import (
    SQUARE_OFF,
    STOP_LOSS,
    TARGET,
    TRAILING_STOP,
    Levels,
    TradeRules,
    Trail,
    check_exit,
    levels,
)
from research.shadow.simulate import Quote

BREAKEVEN_STOP = "BREAKEVEN_STOP"
END_OF_DATA = "END_OF_DATA"


@dataclass(frozen=True)
class Prepared:
    strike: float
    call: bool
    mid0: float
    ask0: float  # the bot's entry reference (stop / target / sizing)
    fill0: float  # the price paid
    lv: Levels


def prepare(e: Entry, p: Pricer, f: Fills, rules: TradeRules) -> Prepared | str:
    """``our_exit_long``'s entry checks: premium band and valid levels, or the refusal reason."""
    call = e.direction > 0
    strike = p.atm(e.spot)
    mid0 = p.value(e.m, e.spot, strike, call)
    if mid0 < rules.min_premium or (rules.max_premium is not None and mid0 > rules.max_premium):
        return "PREMIUM_BAND"
    ask0 = f.quote(mid0)[1]
    lv = levels(ask0, rules)
    if lv is None:
        return "BAD_LEVELS"
    return Prepared(strike, call, mid0, ask0, f.buy(mid0), lv)


def _stop_reason(trail: Trail, be_level: float | None) -> str:
    if be_level is not None and trail.stop <= be_level + 1e-9:
        return BREAKEVEN_STOP
    return TRAILING_STOP if trail.active else STOP_LOSS


def walk_estimated(s: Session, e: Entry, p: Pricer, f: Fills, rules: TradeRules, prep: Prepared, qty: int, *,
                   be_trigger: float | None = None, exit_bar: int = SQUARE_OFF_BAR) -> tuple[OptTrade, bool]:
    """(trade of ``qty`` units, whether the break-even stop was armed). ``e.m < exit_bar`` is required."""
    fq = replace(f, lot=qty)
    strike, call = prep.strike, prep.call
    trail = Trail(rules, prep.lv)
    be_level: float | None = None
    exit_m, exit_mid, reason = exit_bar, None, SQUARE_OFF
    for m in range(e.m + 1, exit_bar + 1):
        if not s.present(m):
            continue
        adv, fav = (s.lo[m], s.h[m]) if call else (s.h[m], s.lo[m])
        p_open = p.value(m, float(s.o[m]), strike, call)
        p_adv = p.value(m, float(adv), strike, call)
        p_fav = p.value(m, float(fav), strike, call)
        stop = trail.stop
        if p_adv <= stop or p_open <= stop:
            exit_m, exit_mid = m, min(p_open, stop)
            reason = _stop_reason(trail, be_level)
            break
        if prep.lv.target is not None and (p_fav >= prep.lv.target or p_open >= prep.lv.target):
            exit_m, exit_mid, reason = m, max(p_open, prep.lv.target), TARGET
            break
        trail.update(p_fav)
        if be_trigger is not None and be_level is None and p_fav >= be_trigger * prep.fill0 - 1e-9:
            be_level = breakeven_level(prep.fill0, qty, fq.sell,
                                       lambda q, b, x: fq.charges("BUY", q, b) + fq.charges("SELL", q, x), f.tick)
            if be_level > trail.stop:
                trail.stop = be_level
        if m == exit_bar:
            exit_m, exit_mid = m, p.value(m, float(s.c[m]), strike, call)
    if exit_mid is None:  # the exit bar was missing: the last bar's close
        last = max((m for m in range(e.m, exit_bar + 1) if s.present(m)), default=e.m)
        exit_m, exit_mid = last, p.value(last, float(s.c[last]), strike, call)
    t = value_trade(LONG_ATM, e, p, fq, [Leg(strike, call, 1)], exit_m, [exit_mid], reason,
                    {"stop0": prep.lv.stop, "target": prep.lv.target, "final_stop": trail.stop,
                     "breakeven_level": be_level})
    return t, be_level is not None


@dataclass(frozen=True)
class QuoteExit:
    exit_time: datetime
    exit_price: float
    reason: str
    armed: bool


def _sell(ref: float, r: TradeRules) -> float:
    steps = math.floor((ref - r.slippage_ticks * r.tick_size) / r.tick_size + 1e-9)
    return round(max(r.tick_size, steps * r.tick_size), 2)


def resim_quotes(quotes: Sequence[Quote], entry_time: datetime, entry_price: float, lv: Levels, r: TradeRules,
                 qty: int, cost_fn: CostFn, *, be_trigger: float | None = None) -> QuoteExit | None:
    """The harness's exit loop on the quotes received after ``entry_time``; None without any later quote."""
    later = [q for q in sorted(quotes, key=lambda q: q.received) if q.received > entry_time]
    if not later:
        return None
    trail = Trail(r, lv)
    be_level: float | None = None
    sell: Callable[[float], float] = lambda x: _sell(x, r)  # noqa: E731
    for q in later:
        trail.update(q.ltp)
        hit = check_exit(q.ltp, trail.stop, lv.target)
        reason = None
        if hit == STOP_LOSS:
            reason = _stop_reason(trail, be_level)
        elif hit == TARGET:
            reason = TARGET
        elif q.received.time() >= r.square_off_start:
            reason = SQUARE_OFF
        if reason is not None:
            ref = q.bid if q.bid else q.ltp
            if reason in (STOP_LOSS, TRAILING_STOP, BREAKEVEN_STOP):
                ref = min(ref, q.ltp)
            price = _sell(ref, r)
            if reason == TARGET and lv.target is not None:
                price = min(price, _sell(lv.target, r))
            return QuoteExit(q.received, price, reason, be_level is not None)
        if be_trigger is not None and be_level is None and q.ltp >= be_trigger * entry_price - 1e-9:
            be_level = breakeven_level(entry_price, qty, sell, cost_fn, r.tick_size)
            if be_level > trail.stop:
                trail.stop = be_level  # effective from the next quote
    last = later[-1]
    return QuoteExit(last.received, _sell(last.bid if last.bid else last.ltp, r), END_OF_DATA, be_level is not None)


__all__ = ["BREAKEVEN_STOP", "END_OF_DATA", "Prepared", "QuoteExit", "prepare", "resim_quotes", "walk_estimated"]
