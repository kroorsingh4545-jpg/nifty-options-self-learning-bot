"""The VWAP + EMA strategy's signal rule on a run of 5-minute candles (pure).

Research may not import ``strategies.vwap_ema`` (isolation), so this restates
its rule with the bot's own indicators (``strategies.indicators``, allowed);
``tests/unit/test_vwap_study_signals_parity.py`` drives the real strategy with
the same candles and requires identical signals.

The rule (``strategies/vwap_ema.py``), on each closed candle: CE when the last
``momentum_bars`` candles all close above the session VWAP and above the EMA,
each close is above the previous one and the EMA slope is positive (PE: the
mirror image). It fires on the transition into the condition only and re-arms
when the condition breaks; a setup true while warming up is not a transition.
Filters: at most ``max_vwap_crosses`` VWAP crosses in the last
``chop_lookback_bars`` candles, and (when ``volume_filter``) the candle's
volume at least ``min_volume_ratio`` x the mean of the previous
``chop_lookback_bars`` candles. Entry window on the candle END. History assumes
every signal was approved, so each direction fires at most ``max_entries``
times a day.

The INDEX PROXY (study S1) feeds index candles with volume 1 (the VWAP becomes
the time-weighted average of the typical price) and ``volume_filter=False``.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from strategies.indicators import EMA, RollingMean, SessionVWAP


@dataclass(frozen=True)
class VwapEmaRule:
    ema_period: int = 20
    momentum_bars: int = 2
    min_volume_ratio: float = 1.2
    max_vwap_crosses: int = 4
    chop_lookback_bars: int = 12
    max_entries: int = 2  # per direction per day
    window_start: time = time(9, 45)
    window_end: time = time(14, 30)
    timeframe: int = 5
    volume_filter: bool = True


@dataclass(frozen=True)
class Candle5:
    """One closed candle; ``start`` / ``end`` are naive session times of ``day``."""

    day: date
    start: time
    o: float
    h: float
    lo: float
    c: float
    volume: float

    def end(self, minutes: int = 5) -> time:
        return (datetime.combine(self.day, self.start) + timedelta(minutes=minutes)).time()


@dataclass(frozen=True)
class VwapSignal:
    day: date
    candle_start: time
    candle_end: time
    direction: int  # +1 CE / -1 PE
    close: float
    vwap: float
    ema: float
    volume_ratio: float
    vwap_crosses: int

    @property
    def option_type(self) -> str:
        return "CE" if self.direction > 0 else "PE"


def vwap_ema_signals(candles: Iterable[Candle5], rule: VwapEmaRule) -> list[VwapSignal]:
    """Signals over consecutive sessions (the EMA carries across days, as the
    bot seeds it from the previous session; everything else resets daily)."""
    p = rule
    ema = EMA(p.ema_period)
    out: list[VwapSignal] = []
    day: date | None = None
    vwap_ind = SessionVWAP()
    vol = RollingMean(p.chop_lookback_bars)
    sides: deque[int] = deque(maxlen=p.chop_lookback_bars + 1)
    recent: deque[Candle5] = deque(maxlen=p.momentum_bars + 1)
    armed = {1: True, -1: True}
    entries = {1: 0, -1: 0}
    for cd in sorted(candles, key=lambda x: (x.day, x.start)):
        if cd.day != day:
            day = cd.day
            vwap_ind = SessionVWAP()
            vol = RollingMean(p.chop_lookback_bars)
            sides.clear()
            recent.clear()
            armed = {1: True, -1: True}
            entries = {1: 0, -1: 0}
        avg_before = vol.mean
        vwap = vwap_ind.update(cd.day, cd.h, cd.lo, cd.c, cd.volume)
        e = ema.update(cd.c)
        vol.update(cd.volume)
        recent.append(cd)
        if vwap is not None:
            sides.append(1 if cd.c > vwap else -1)
        sl = list(sides)
        crosses = sum(1 for a, b in zip(sl, sl[1:], strict=False) if a != b)
        slope = ema.slope or 0.0
        ratio = cd.volume / avg_before if avg_before else 0.0
        bull = bear = False
        if vwap is not None and len(recent) >= p.momentum_bars + 1:
            rs = list(recent)
            bars, prev = rs[-p.momentum_bars:], rs[-p.momentum_bars - 1]
            pairs = list(zip([prev, *bars[:-1]], bars, strict=False))
            bull = all(b.c > vwap and b.c > e for b in bars) and slope > 0 and all(y.c > x.c for x, y in pairs)
            bear = all(b.c < vwap and b.c < e for b in bars) and slope < 0 and all(y.c < x.c for x, y in pairs)
        if not bull:
            armed[1] = True
        if not bear:
            armed[-1] = True
        if vwap is None or not ema.ready or len(recent) < p.momentum_bars + 1:
            if bull:
                armed[1] = False
            if bear:
                armed[-1] = False
            continue
        if not (bull or bear):
            continue
        end = cd.end(p.timeframe)
        if not p.window_start <= end < p.window_end:
            continue
        if crosses > p.max_vwap_crosses:
            continue
        if p.volume_filter and ratio < p.min_volume_ratio:
            continue
        d = 1 if bull else -1
        if not armed[d] or entries[d] >= p.max_entries:
            continue
        armed[d] = False
        entries[d] += 1
        out.append(VwapSignal(cd.day, cd.start, end, d, cd.c, vwap, e, ratio, crosses))
    return out


def five_minute_candles(day: date, bars: dict[time, tuple[float, float, float, float, float]],
                        session_open: time = time(9, 15), minutes: int = 5) -> list[Candle5]:
    """5-minute candles aligned to ``session_open`` from {1-minute START: (o, h, l, c, volume)}; a candle is
    built from the minutes present, and a candle with none is skipped."""
    groups: dict[int, list[time]] = {}
    base = session_open.hour * 60 + session_open.minute
    for t in sorted(bars):
        k = (t.hour * 60 + t.minute - base) // minutes
        if k >= 0:
            groups.setdefault(k, []).append(t)
    out = []
    for k, ts in sorted(groups.items()):
        b = [bars[t] for t in ts]
        start = (datetime.combine(day, session_open) + timedelta(minutes=k * minutes)).time()
        out.append(Candle5(day, start, b[0][0], max(x[1] for x in b), min(x[2] for x in b), b[-1][3],
                           sum(x[4] for x in b)))
    return out


__all__ = ["Candle5", "VwapEmaRule", "VwapSignal", "five_minute_candles", "vwap_ema_signals"]
