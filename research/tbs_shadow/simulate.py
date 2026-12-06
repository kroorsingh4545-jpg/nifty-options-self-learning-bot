"""TBS shadow simulators S1 (09:20 iron butterfly) and S2 (13:30 far-OTM credit spreads), design tbs.v1 (pure).

Recorded quotes in, a report out. Every leg is filled at the RECORDED bid / ask plus slippage, with charges per
order from ``Fills.charges`` (the backtest cost model, composed in ``research/__main__.py``); no option model is
used. Nothing here can place an order: it has no broker, no execution and no configuration import, and its only
output is a dictionary. S1 and S2 are not bot strategies.
"""

from __future__ import annotations

import bisect
import math
import statistics
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any

from research.multileg.legs import OptionLeg, covered, max_loss_per_unit
from research.orb_study.options import Fills
from research.tbs_shadow.registration import (
    ENTRY_SPREAD_SHARE,
    EXIT_TIME,
    MAX_LOSS_PER_TRADE,
    MAX_LOTS,
    MIN_SESSIONS_FOR_EVALUATION,
    MIN_SPREAD_LIMIT,
    MONITOR_SECONDS,
    OPTION_QUOTE_MAX_AGE_S,
    RISK_PER_TRADE,
    S1_ENTRY,
    S1_LEG_STOP,
    S1_WING_STRIKES,
    S2_DELTA_RANGE,
    S2_DELTA_TARGET,
    S2_ENTRY,
    S2_LEG_STOP,
    S2_WING_STRIKES,
    STALE_QUOTE_MAX_AGE_S,
    STRIKE_STEP,
    STUDY_VERSION,
)


@dataclass(frozen=True)
class Q:
    """One recorded quote of one contract."""

    ms: int  # receipt time, epoch milliseconds
    bid: float | None
    ask: float | None
    delta: float | None = None

    @property
    def mid(self) -> float | None:
        if self.bid is None or self.ask is None or self.bid <= 0 or self.ask < self.bid:
            return None
        return (self.bid + self.ask) / 2


@dataclass
class Series:
    """The recorded quotes of one contract in one session, oldest first."""

    quotes: list[Q]
    times: list[int] = field(init=False)

    def __post_init__(self) -> None:
        self.quotes.sort(key=lambda q: q.ms)
        self.times = [q.ms for q in self.quotes]

    def at(self, ms: int, max_age_s: float) -> Q | None:
        """The newest quote at or before ``ms`` with a usable mid, at most ``max_age_s`` old."""
        i = bisect.bisect_right(self.times, ms) - 1
        while i >= 0 and self.times[i] >= ms - max_age_s * 1000:
            if self.quotes[i].mid is not None:
                return self.quotes[i]
            i -= 1
        return None

    def last(self, ms: int) -> Q | None:
        """The newest usable quote at or before ``ms``, however old."""
        return self.at(ms, math.inf)


@dataclass(frozen=True)
class Chain:
    """One session of the nearest expiry: (strike, call) -> recorded quotes, and the NIFTY index spot."""

    day: date
    expiry: date
    dte: int
    options: Mapping[tuple[float, bool], Series]
    spot: Callable[[int], float | None]  # epoch ms -> the last fresh index quote (or None)
    to_ms: Callable[[date, time], int]


# ---------------------------------------------------------------------- #
# Fills
# ---------------------------------------------------------------------- #
def sell_price(bid: float, f: Fills) -> float:
    return round(max(f.tick, math.floor((bid - f.slippage) / f.tick + 1e-9) * f.tick), 2)


def buy_price(ask: float, f: Fills) -> float:
    return round(math.ceil((ask + f.slippage) / f.tick - 1e-9) * f.tick, 2)


def entry_quote_ok(q: Q) -> bool:
    mid = q.mid
    if mid is None or q.ask is None or q.bid is None:
        return False
    return q.ask - q.bid <= max(MIN_SPREAD_LIMIT, ENTRY_SPREAD_SHARE * mid)


@dataclass(frozen=True)
class Side:
    """One credit spread: the short leg and its own long wing, same type, same expiry."""

    call: bool
    short: float
    wing: float

    @property
    def width(self) -> float:
        return abs(self.wing - self.short)


@dataclass
class OpenSide:
    side: Side
    short_mid0: float
    short_px0: float
    wing_px0: float
    short_q0: Q
    wing_q0: Q
    closed_at: str | None = None
    reason: str | None = None
    short_px1: float | None = None
    wing_px1: float | None = None
    stale: bool = False


# ---------------------------------------------------------------------- #
# Strike choice
# ---------------------------------------------------------------------- #
def atm_strike(strikes: Sequence[float], spot: float) -> float | None:
    """The strike nearest the spot (tie: the lower one)."""
    return min(strikes, key=lambda s: (abs(s - spot), s)) if strikes else None


def s1_sides(ch: Chain, ms: int, spot: float) -> tuple[list[Side] | None, str]:
    def quoted(k: float, call: bool) -> bool:
        s = ch.options.get((k, call))
        return s is not None and s.at(ms, OPTION_QUOTE_MAX_AGE_S) is not None

    both = sorted({k for k, _ in ch.options if quoted(k, True) and quoted(k, False)})
    atm = atm_strike(both, spot)
    if atm is None:
        return None, "no ATM call and put quoted"
    w = S1_WING_STRIKES * STRIKE_STEP
    return [Side(True, atm, atm + w), Side(False, atm, atm - w)], ""


def delta_wing(ch: Chain, ms: int, short: float, call: bool, target: float) -> float | None:
    """tbs.v4 S1c: the recorded strike beyond ``short`` (above it for a call, below for a put) whose |delta| at
    ``ms`` is nearest ``target`` (tie: further OTM); None if that side's recorded deltas do not bracket ``target``
    (the target-delta strike is outside the recorded band)."""
    seen: list[tuple[float, float]] = []  # (|delta|, strike)
    for (k, c), s in ch.options.items():
        if c is not call or (call and k <= short) or (not call and k >= short):
            continue
        q = s.at(ms, OPTION_QUOTE_MAX_AGE_S)
        if q is not None and q.delta is not None:
            seen.append((abs(q.delta), k))
    if not seen or min(d for d, _ in seen) > target or max(d for d, _ in seen) < target:
        return None
    return min(seen, key=lambda dk: (abs(dk[0] - target), -abs(dk[1] - short)))[1]


def s1_delta_wing_sides(ch: Chain, ms: int, spot: float, target: float) -> tuple[list[Side] | None, str]:
    """tbs.v4 S1c: S1's ATM shorts, each wing at the recorded strike nearest ``target`` |delta|."""
    atm_sides, why = s1_sides(ch, ms, spot)
    if atm_sides is None:
        return None, why
    atm = atm_sides[0].short
    sides: list[Side] = []
    for call in (True, False):
        k = delta_wing(ch, ms, atm, call, target)
        if k is None:
            return None, f"no data: {target:g}-delta {'call' if call else 'put'} wing not in the recorded band"
        sides.append(Side(call, atm, k))
    return sides, ""


def s2_short(ch: Chain, ms: int, spot: float, call: bool) -> float | None:
    """The OTM strike whose recorded |delta| is in the registered range and closest to the target (tie: further
    OTM)."""
    lo, hi = S2_DELTA_RANGE
    best: tuple[float, float, float] | None = None
    for (k, c), s in ch.options.items():
        if c is not call or (call and k <= spot) or (not call and k >= spot):
            continue
        q = s.at(ms, OPTION_QUOTE_MAX_AGE_S)
        if q is None or q.delta is None or not lo <= abs(q.delta) <= hi:
            continue
        key = (abs(abs(q.delta) - S2_DELTA_TARGET), -abs(k - spot), k)
        if best is None or key < best:
            best = key
    return None if best is None else best[2]


def s2_sides(ch: Chain, ms: int, spot: float) -> tuple[list[Side] | None, str]:
    w = S2_WING_STRIKES * STRIKE_STEP
    sides = []
    for call in (True, False):
        k = s2_short(ch, ms, spot, call)
        if k is None:
            return None, f"no recorded {'call' if call else 'put'} with |delta| in {S2_DELTA_RANGE}"
        sides.append(Side(call, k, k + w if call else k - w))
    return sides, ""


# ---------------------------------------------------------------------- #
# Risk and sizing
# ---------------------------------------------------------------------- #
def legs_of(sides: Sequence[Side]) -> list[OptionLeg]:
    return [lg for s in sides for lg in (OptionLeg(s.short, s.call, -1), OptionLeg(s.wing, s.call, 1))]


def round_trip_charges(opened: Sequence[OpenSide], f: Fills, qty: int) -> float:
    """Charges of opening and (estimated, at the entry prices) closing every leg."""
    return sum(f.charges("SELL", qty, o.short_px0) + f.charges("BUY", qty, o.short_px0)
               + f.charges("BUY", qty, o.wing_px0) + f.charges("SELL", qty, o.wing_px0) for o in opened)


def risk_per_lot(opened: Sequence[OpenSide], stop: float, f: Fills) -> float:
    """Loss if every side's stop is hit (each capped at its spread's max loss) per lot, plus round-trip charges:
    the bot's own risk-per-trade definition (stop distance + slippage + charges) applied per side."""
    per_unit = 0.0
    for o in opened:
        assert o.short_q0.ask is not None and o.short_q0.bid is not None and o.wing_q0.bid is not None
        stop_buy = (1 + stop) * o.short_mid0 + (o.short_q0.ask - o.short_q0.bid) / 2 + f.slippage
        wing_sell = max(o.wing_q0.bid - f.slippage, 0.0)
        at_stop = (stop_buy - o.short_px0) + (o.wing_px0 - wing_sell)
        spread_max = o.side.width - (o.short_px0 - o.wing_px0) + 2 * f.slippage
        per_unit += min(at_stop, spread_max)
    return per_unit * f.lot + round_trip_charges(opened, f, f.lot)


def max_loss_per_lot(opened: Sequence[OpenSide], f: Fills) -> float:
    """Worst P&L at expiry from the filled entry, per lot, plus round-trip charges."""
    entry_cash = sum(o.wing_px0 - o.short_px0 for o in opened)
    return max_loss_per_unit(legs_of([o.side for o in opened]), entry_cash) * f.lot + round_trip_charges(
        opened, f, f.lot)


def lots_for(rpl: float, mlpl: float) -> int:
    if rpl <= 0 or mlpl <= 0 or not math.isfinite(mlpl):
        return 0
    return max(0, min(math.floor(RISK_PER_TRADE / rpl), math.floor(MAX_LOSS_PER_TRADE / mlpl), MAX_LOTS))


# ---------------------------------------------------------------------- #
# One trade
# ---------------------------------------------------------------------- #
def _clock(ms: int, ch: Chain) -> str:
    base = ch.to_ms(ch.day, time(0, 0))
    return (datetime.combine(ch.day, time(0, 0)) + timedelta(milliseconds=ms - base)).strftime("%H:%M:%S")


def _close_side(o: OpenSide, ch: Chain, ms: int, f: Fills, reason: str) -> None:
    sq = ch.options[(o.side.short, o.side.call)].at(ms, OPTION_QUOTE_MAX_AGE_S)
    wq = ch.options[(o.side.wing, o.side.call)].at(ms, OPTION_QUOTE_MAX_AGE_S)
    if sq is None or wq is None:
        o.stale = True
        sq = sq or ch.options[(o.side.short, o.side.call)].last(ms) or o.short_q0
        wq = wq or ch.options[(o.side.wing, o.side.call)].last(ms) or o.wing_q0
    assert sq.ask is not None and wq.bid is not None
    o.short_px1, o.wing_px1 = buy_price(sq.ask, f), sell_price(wq.bid, f)
    o.closed_at, o.reason = _clock(ms, ch), reason


def _pnl(opened: Sequence[OpenSide], f: Fills, qty: int, marks: Mapping[int, tuple[float, float]] | None = None
         ) -> tuple[float, float, float]:
    """(net, gross at fills before charges, charges) for ``qty`` units per leg; open sides valued at ``marks``
    (index -> (short buy price, wing sell price))."""
    gross = charges = 0.0
    for i, o in enumerate(opened):
        if o.short_px1 is not None and o.wing_px1 is not None:
            s1, w1 = o.short_px1, o.wing_px1
        else:
            assert marks is not None
            s1, w1 = marks[i]
        gross += (o.short_px0 - s1 + w1 - o.wing_px0) * qty
        charges += (f.charges("SELL", qty, o.short_px0) + f.charges("BUY", qty, s1)
                    + f.charges("BUY", qty, o.wing_px0) + f.charges("SELL", qty, w1))
    return gross - charges, gross, charges


def run_trade(ch: Chain, sides: Sequence[Side], entry: time, stop: float, f: Fills, *, lots: int | None = None,
              side_stops: bool = True, position_stop: str = "RISK") -> dict[str, Any]:
    """Open ``sides`` at ``entry``, monitor every minute, close on the side stops, the position stop or the time
    exit. ``lots`` None = size by the registered rule; an int = that many lots (the descriptive 1-lot run).
    tbs.v2 switches (the defaults are tbs.v1): ``side_stops`` False = no per-side stop; ``position_stop``
    "RISK" = close all at minus the risk to the stops, "MAX_LOSS" = at minus the max loss at expiry (+ charges).
    tbs.v3: "MAX_LOSS_PRICE" = close all when the PRICE loss on mids reaches the max loss at expiry from the entry
    mids (no spread, slippage or charge in the stop; they are in the result); only without side stops."""
    if position_stop not in ("RISK", "MAX_LOSS", "MAX_LOSS_PRICE"):
        raise ValueError(f"unknown position stop {position_stop!r}")
    if position_stop == "MAX_LOSS_PRICE" and side_stops:
        raise ValueError("the price-only position stop is registered only without side stops (tbs.v3 S1b)")
    if not covered(legs_of(sides)):  # defined risk only: never simulate a naked short
        return {"outcome": "NO_DATA", "why": "structure not covered"}
    ms0 = ch.to_ms(ch.day, entry)
    opened: list[OpenSide] = []
    for s in sides:
        sq_series, wq_series = ch.options.get((s.short, s.call)), ch.options.get((s.wing, s.call))
        sq = sq_series.at(ms0, OPTION_QUOTE_MAX_AGE_S) if sq_series else None
        wq = wq_series.at(ms0, OPTION_QUOTE_MAX_AGE_S) if wq_series else None
        if sq is None or wq is None:
            what = "short" if sq is None else "wing"
            return {"outcome": "NO_DATA", "why": f"no fresh {what} quote ({s.short if sq is None else s.wing:g}"
                                                  f"{'CE' if s.call else 'PE'})"}
        if not (entry_quote_ok(sq) and entry_quote_ok(wq)):
            return {"outcome": "NO_DATA", "why": "entry spread too wide"}
        assert sq.bid is not None and wq.ask is not None and sq.mid is not None
        opened.append(OpenSide(s, sq.mid, sell_price(sq.bid, f), buy_price(wq.ask, f), sq, wq))
    rpl, mlpl = risk_per_lot(opened, stop, f), max_loss_per_lot(opened, f)
    sized = lots_for(rpl, mlpl)
    n = sized if lots is None else lots
    base = {"strikes": [{"type": "CE" if o.side.call else "PE", "short": o.side.short, "wing": o.side.wing,
                         "short_px": o.short_px0, "wing_px": o.wing_px0,
                         "delta": o.short_q0.delta} for o in opened],
            "credit_per_unit": round(sum(o.short_px0 - o.wing_px0 for o in opened), 2),
            "risk_per_lot": round(rpl, 2), "max_loss_per_lot": round(mlpl, 2), "lots": n}
    if n == 0:
        return {"outcome": "NO_TRADE_RISK", **base}
    qty = n * f.lot
    planned = (rpl if position_stop == "RISK" else mlpl) * n
    entry_mid_cash = sum((o.wing_q0.mid or 0.0) - o.short_mid0 for o in opened)
    price_limit = max_loss_per_unit(legs_of([o.side for o in opened]), entry_mid_cash) * qty
    end = ch.to_ms(ch.day, EXIT_TIME)
    ms = ms0 + MONITOR_SECONDS * 1000
    exit_reason = "TIME_EXIT"
    while ms < end and any(o.closed_at is None for o in opened):
        marks: dict[int, tuple[float, float]] = {}
        mids: dict[int, tuple[float, float]] = {}
        for i, o in enumerate(opened):
            if o.closed_at is not None:
                continue
            sq = ch.options[(o.side.short, o.side.call)].at(ms, STALE_QUOTE_MAX_AGE_S)
            wq = ch.options[(o.side.wing, o.side.call)].at(ms, STALE_QUOTE_MAX_AGE_S)
            if sq is None or wq is None or sq.mid is None or wq.mid is None:
                continue  # no usable quote this minute: nothing can trigger on it
            if side_stops and sq.mid >= (1 + stop) * o.short_mid0:
                _close_side(o, ch, ms, f, "SIDE_STOP")
                continue
            assert sq.ask is not None and wq.bid is not None
            marks[i] = (buy_price(sq.ask, f), sell_price(wq.bid, f))
            mids[i] = (sq.mid, wq.mid)
        if all(o.closed_at is not None or i in marks for i, o in enumerate(opened)):
            if position_stop == "MAX_LOSS_PRICE":
                price_loss = sum((s_mid - o.short_mid0) - (w_mid - (o.wing_q0.mid or 0.0))
                                 for o, (s_mid, w_mid) in ((opened[i], m) for i, m in mids.items())) * qty
                hit = price_loss >= price_limit
            else:
                net, _, _ = _pnl(opened, f, qty, marks)
                hit = net <= -planned
            if hit and any(o.closed_at is None for o in opened):
                for o in opened:
                    if o.closed_at is None:
                        _close_side(o, ch, ms, f, "POSITION_STOP")
                exit_reason = "POSITION_STOP"
                break
        ms += MONITOR_SECONDS * 1000
    for o in opened:
        if o.closed_at is None:
            _close_side(o, ch, end, f, "TIME_EXIT")
    net, gross, charges = _pnl(opened, f, qty)
    mid_credit = sum(o.short_mid0 - (o.wing_q0.mid or 0.0) for o in opened) * qty
    return {"outcome": "TRADED", **base,
            "exit": exit_reason if exit_reason == "POSITION_STOP" else
            ("SIDE_STOP" if any(o.reason == "SIDE_STOP" for o in opened) else "TIME_EXIT"),
            "sides": [{"type": "CE" if o.side.call else "PE", "closed_at": o.closed_at, "reason": o.reason,
                       "short_px1": o.short_px1, "wing_px1": o.wing_px1, "stale": o.stale} for o in opened],
            "net": round(net, 2), "gross_at_fills": round(gross, 2), "charges": round(charges, 2),
            "execution": round(mid_credit - sum(o.short_px0 - o.wing_px0 for o in opened) * qty, 2),
            "planned_risk": round(planned, 2), "stale": any(o.stale for o in opened)}


# ---------------------------------------------------------------------- #
# Sessions and the report
# ---------------------------------------------------------------------- #
STRATEGIES = {"S1": (S1_ENTRY, S1_LEG_STOP, s1_sides), "S2": (S2_ENTRY, S2_LEG_STOP, s2_sides)}


def run_session(ch: Chain, f: Fills) -> dict[str, dict[str, Any]]:
    """One session: one S1 and one S2 trade at most (one trade per strategy per day)."""
    out: dict[str, dict[str, Any]] = {}
    for name, (entry, stop, choose) in STRATEGIES.items():
        ms0 = ch.to_ms(ch.day, entry)
        spot = ch.spot(ms0)
        row: dict[str, Any] = {"day": ch.day.isoformat(), "expiry": ch.expiry.isoformat(), "dte": ch.dte,
                               "spot": spot}
        if spot is None:
            out[name] = {**row, "outcome": "NO_DATA", "why": "no fresh NIFTY quote"}
            continue
        sides, why = choose(ch, ms0, spot)
        if sides is None:
            out[name] = {**row, "outcome": "NO_DATA", "why": why}
            continue
        sized = run_trade(ch, sides, entry, stop, f)
        one = run_trade(ch, sides, entry, stop, f, lots=1)
        out[name] = {**row, **sized, "unsized_1_lot": {k: one.get(k) for k in ("outcome", "exit", "net", "charges",
                                                                                "gross_at_fills", "sides")}}
    return out


def _stats(xs: Sequence[float]) -> dict[str, Any]:
    if not xs:
        return {"n": 0}
    return {"n": len(xs), "total": round(sum(xs), 2), "mean": round(statistics.fmean(xs), 2),
            "median": round(statistics.median(xs), 2), "win_share": round(sum(x > 0 for x in xs) / len(xs), 3)}


def summarise(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    with_data = [r for r in rows if r["outcome"] != "NO_DATA"]
    traded = [r for r in rows if r["outcome"] == "TRADED"]
    one = [r["unsized_1_lot"] for r in with_data if r.get("unsized_1_lot", {}).get("outcome") == "TRADED"]
    by_dte: dict[str, Any] = {}
    for d in sorted({r["dte"] for r in with_data}):
        sub = [r["unsized_1_lot"]["net"] for r in with_data if r["dte"] == d
               and r["unsized_1_lot"].get("outcome") == "TRADED"]
        by_dte[str(d)] = _stats(sub)
    exits: dict[str, int] = {}
    for u in one:
        exits[u["exit"]] = exits.get(u["exit"], 0) + 1
    gross = sum(u["gross_at_fills"] for u in one)
    charges = sum(u["charges"] for u in one)
    return {
        "sessions": len(rows), "with_data": len(with_data), "traded_sized": len(traded),
        "no_trade_risk": sum(r["outcome"] == "NO_TRADE_RISK" for r in rows),
        "no_data": len(rows) - len(with_data),
        "no_data_reasons": _count(r.get("why", "") for r in rows if r["outcome"] == "NO_DATA"),
        "sized": _stats([r["net"] for r in traded]),
        "sized_lots": _count(str(r["lots"]) for r in traded),
        "unsized_1_lot": _stats([u["net"] for u in one]),
        "unsized_1_lot_exits": exits,
        "unsized_1_lot_charges_share_of_gross": round(charges / gross, 3) if gross > 0 else None,
        "unsized_1_lot_by_dte": by_dte,
        "risk_per_lot_median": round(statistics.median([r["risk_per_lot"] for r in with_data]), 2)
        if with_data else None,
        "max_loss_per_lot_median": round(statistics.median([r["max_loss_per_lot"] for r in with_data]), 2)
        if with_data else None,
        "status": "INSUFFICIENT" if len(with_data) < MIN_SESSIONS_FOR_EVALUATION else "READY_FOR_EVALUATION",
    }


def _count(xs: Any) -> dict[str, int]:
    out: dict[str, int] = {}
    for x in xs:
        out[x] = out.get(x, 0) + 1
    return out


def run(chains: Sequence[Chain], f: Fills, *, data: dict[str, Any] | None = None) -> dict[str, Any]:
    per: dict[str, list[dict[str, Any]]] = {name: [] for name in STRATEGIES}
    for ch in sorted(chains, key=lambda c: c.day):
        for name, row in run_session(ch, f).items():
            per[name].append(row)
    return {"study": STUDY_VERSION, "shadow_only": True, "lot": f.lot, "data": data or {},
            "summary": {name: summarise(rows) for name, rows in per.items()}, "sessions": per}


def render(rep: dict[str, Any]) -> list[str]:
    out = [f"TBS shadow ({rep['study']}): S1 09:20 iron butterfly, S2 13:30 far-OTM credit spreads; recorded "
           f"bid / ask; Rs {RISK_PER_TRADE:,.0f} risk per trade; SHADOW ONLY (no order, no verdict)", ""]
    for name, s in rep["summary"].items():
        out.append(f"{name}: {s['sessions']} sessions, {s['with_data']} with data, {s['traded_sized']} traded at the "
                   f"budget, {s['no_trade_risk']} NO_TRADE_RISK, {s['no_data']} NO_DATA -> {s['status']}")
        if s["no_data_reasons"]:
            out.append("  NO_DATA: " + "; ".join(f"{k} x{v}" for k, v in s["no_data_reasons"].items()))
        if s["risk_per_lot_median"] is not None:
            out.append(f"  median risk per lot Rs {s['risk_per_lot_median']:,.0f}, median max loss per lot "
                       f"Rs {s['max_loss_per_lot_median']:,.0f}")
        z = s["sized"]
        if z["n"]:
            out.append(f"  sized: n {z['n']}, total Rs {z['total']:,.0f}, mean Rs {z['mean']:,.0f}, win share "
                       f"{z['win_share']:.0%}, lots {s['sized_lots']}")
        u = s["unsized_1_lot"]
        if u["n"]:
            out.append(f"  UNSIZED_1_LOT (descriptive): n {u['n']}, total Rs {u['total']:,.0f}, mean Rs "
                       f"{u['mean']:,.0f}, median Rs {u['median']:,.0f}, win share {u['win_share']:.0%}, exits "
                       f"{s['unsized_1_lot_exits']}, charges / gross "
                       f"{s['unsized_1_lot_charges_share_of_gross']}")
            out.append("  by DTE (1 lot): " + ", ".join(f"{d}: n {v['n']} mean Rs {v.get('mean', 0):,.0f}"
                                                         for d, v in s["unsized_1_lot_by_dte"].items()))
        out.append("")
    out.append("Per session (outcome | lots | credit/unit | risk/lot | net | 1-lot net | exit):")
    for name, rows in rep["sessions"].items():
        for r in rows:
            u = r.get("unsized_1_lot") or {}
            out.append(f"  {name} {r['day']} dte {r['dte']}: {r['outcome']:<13} lots {r.get('lots', '-')} | "
                       f"{r.get('credit_per_unit', '-')} | {r.get('risk_per_lot', '-')} | {r.get('net', '-')} | "
                       f"{u.get('net') if u.get('net') is not None else '-'} | {u.get('exit') or r.get('why', '')}")
    return out


__all__ = ["STRATEGIES", "Chain", "OpenSide", "Q", "Series", "Side", "atm_strike", "buy_price", "entry_quote_ok",
           "delta_wing", "legs_of", "lots_for", "max_loss_per_lot", "render", "risk_per_lot", "run", "run_session",
           "run_trade", "s1_delta_wing_sides", "s1_sides", "s2_sides", "s2_short", "sell_price", "summarise"]
