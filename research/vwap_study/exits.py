"""Exit variants of study S1 on an ESTIMATED long ATM option (pure).

Every variant uses the E1 machinery (``research.orb_study.options``): the
Black-Scholes ``Pricer`` (ESTIMATE, not real option prices), the cost-model
``Fills`` and the bot's stop / target / trailing rules
(``research.shadow.rules``). Each 1-minute bar after entry: the stop on the
bar's adverse extreme first, then the target on the favourable extreme, then
(H6 time stop) the bar's close, then the trailing stop moves on the favourable
extreme (effective from the next bar). A level the bar opened through fills at
the bar's open. Square-off at the close of the 15:09 bar.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from research.orb_study.data import SQUARE_OFF_BAR, Session
from research.orb_study.options import LONG_ATM, Fills, Leg, OptTrade, Pricer, value_trade
from research.orb_study.setups import Entry
from research.shadow.rules import TRAILING_STOP, Levels, TradeRules, Trail, levels

STOP_LOSS, TARGET, SQUARE_OFF, TIME_STOP = "STOP_LOSS", "TARGET", "SQUARE_OFF", "TIME_STOP"


@dataclass(frozen=True)
class ExitSpec:
    """One exit variant. ``None`` fields keep the bot's value."""

    name: str
    target_r: float | None = None  # fixed target in R (sets target_mode R_MULTIPLE)
    no_target: bool = False
    trailing: bool | None = None
    trail_activation: float | None = None  # PREMIUM_PERCENT of entry
    trail_step: float | None = None  # PREMIUM_PERCENT of the peak
    time_stop_minutes: int | None = None  # exit if not above the entry fill this many minutes after entry
    half_at_r: float | None = None  # 2 lots: one sold at this R, the other stop -> entry, no target, trailing

    def rules(self, base: TradeRules) -> TradeRules:
        r = base
        if self.target_r is not None:
            r = replace(r, target_mode="R_MULTIPLE", target_value=self.target_r)
        if self.trailing is not None:
            r = replace(r, trailing_enabled=self.trailing)
        if self.trail_activation is not None:
            r = replace(r, trailing_mode="PREMIUM_PERCENT", trailing_activation=self.trail_activation)
        if self.trail_step is not None:
            r = replace(r, trailing_mode="PREMIUM_PERCENT", trailing_step=self.trail_step)
        return r


#: the pre-registered variants (STUDY_S1 s1.v2: H1, H2, H6)
BOT = ExitSpec("BOT")
H2_EXITS = (ExitSpec("HOLD", no_target=True, trailing=False), ExitSpec("T1R", target_r=1.0, trailing=False),
            ExitSpec("T2R", target_r=2.0, trailing=False), ExitSpec("T3R", target_r=3.0, trailing=False))
H6_EXITS = (ExitSpec("TIME15", time_stop_minutes=15), ExitSpec("TIME30", time_stop_minutes=30),
            ExitSpec("HALF", half_at_r=1.0), ExitSpec("TRAIL25", trail_activation=25.0, trail_step=10.0),
            ExitSpec("TRAIL40", trail_activation=40.0, trail_step=15.0, no_target=True))  # s1.v2: no fixed target


def simulate(s: Session, e: Entry, p: Pricer, f: Fills, base: TradeRules, spec: ExitSpec,
             exit_bar: int = SQUARE_OFF_BAR) -> OptTrade | str:
    """One estimated long ATM trade with exit ``spec``; a refusal reason where the bot would not trade."""
    if e.m >= exit_bar:
        return "AFTER_SQUARE_OFF"
    rules = spec.rules(base)
    call = e.direction > 0
    strike = p.atm(e.spot)
    mid0 = p.value(e.m, e.spot, strike, call)
    if mid0 < rules.min_premium or (rules.max_premium is not None and mid0 > rules.max_premium):
        return "PREMIUM_BAND"
    lv: Levels | None = levels(f.quote(mid0)[1], rules)
    if lv is None:
        return "BAD_LEVELS"
    target = None if spec.no_target else lv.target
    if spec.half_at_r is not None:
        target = lv.entry + spec.half_at_r * lv.risk_per_unit
    fill0 = f.buy(mid0)
    r_rupees = (fill0 - lv.stop) * f.lot
    trail = Trail(rules, lv)
    open_lots = 2 if spec.half_at_r is not None else 1
    exits: list[tuple[int, float, str]] = []  # (bar, mid, reason) per lot closed
    for m in range(e.m + 1, exit_bar + 1):
        if not s.present(m):
            continue
        adv, fav = (s.lo[m], s.h[m]) if call else (s.h[m], s.lo[m])
        p_open = p.value(m, float(s.o[m]), strike, call)
        p_adv = p.value(m, float(adv), strike, call)
        p_fav = p.value(m, float(fav), strike, call)
        stop = trail.stop
        if p_adv <= stop or p_open <= stop:
            reason = TRAILING_STOP if trail.active else STOP_LOSS
            exits += [(m, min(p_open, stop), reason)] * open_lots
            open_lots = 0
            break
        if target is not None and (p_fav >= target or p_open >= target):
            exits.append((m, max(p_open, target), TARGET))
            open_lots -= 1
            if not open_lots:
                break
            target = None  # HALF: the second lot runs with its stop at the entry fill, no target
            trail.stop = max(trail.stop, fill0)
        if spec.time_stop_minutes is not None and m == e.m + spec.time_stop_minutes:
            mid = p.value(m, float(s.c[m]), strike, call)
            if mid <= fill0:
                exits += [(m, mid, TIME_STOP)] * open_lots
                open_lots = 0
                break
        trail.update(p_fav)
    if open_lots:
        last = max((m for m in range(e.m, exit_bar + 1) if s.present(m)), default=e.m)
        exits += [(last, p.value(last, float(s.c[last]), strike, call), SQUARE_OFF)] * open_lots
    legs = [Leg(strike, call, 1)] * len(exits)
    t = value_trade(LONG_ATM, e, p, f, legs, exits[-1][0], [x[1] for x in exits], exits[-1][2],
                    {"stop0": lv.stop, "target0": lv.target, "final_stop": trail.stop, "r_rupees": round(r_rupees, 2),
                     "fill0": fill0, "lots": len(exits), "exit_reasons": [x[2] for x in exits]})
    if len(exits) > 1:  # per lot
        t.net, t.gross, t.costs = round(t.net / 2, 2), round(t.gross / 2, 2), round(t.costs / 2, 2)
        t.entry_cash, t.max_loss = round(t.entry_cash / 2, 2), round(t.max_loss / 2, 2)
        t.exit_reason = "+".join(x[2] for x in exits)
    return t


__all__ = ["BOT", "H2_EXITS", "H6_EXITS", "SQUARE_OFF", "STOP_LOSS", "TARGET", "TIME_STOP", "ExitSpec", "simulate"]
