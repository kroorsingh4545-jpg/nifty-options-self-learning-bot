"""Study S1 calibration and proxy check (pure).

* calibration: the bot's PAPER vwap_ema signals / trades vs the restated rule
  replayed on the futures candles the bot recorded (and on the index proxy);
* proxy check: on sessions with recorded futures candles, the REAL rule on
  futures (real VWAP, volume filter on, and off) vs the PROXY rule on the
  index for the same sessions.

A match is the same direction with candle ends at most ``tolerance`` minutes
apart (each signal matched at most once, nearest first).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime, time
from typing import Any

#: (day, candle end, direction +1 CE / -1 PE)
Key = tuple[date, time, int]


def _minutes(t: time) -> int:
    return t.hour * 60 + t.minute


def match(a: Sequence[Key], b: Sequence[Key], tolerance: int = 5) -> tuple[list[tuple[Key, Key]], list[Key],
                                                                          list[Key]]:
    """(matched pairs, only in ``a``, only in ``b``)."""
    free = list(b)
    pairs: list[tuple[Key, Key]] = []
    only_a: list[Key] = []
    for x in sorted(a):
        cands = [y for y in free if y[0] == x[0] and y[2] == x[2] and abs(_minutes(y[1]) - _minutes(x[1])) <=
                 tolerance]
        if not cands:
            only_a.append(x)
            continue
        y = min(cands, key=lambda k: (abs(_minutes(k[1]) - _minutes(x[1])), k[1]))
        free.remove(y)
        pairs.append((x, y))
    return pairs, only_a, sorted(free)


def compare(name_a: str, a: Sequence[Key], name_b: str, b: Sequence[Key], tolerance: int = 5) -> dict[str, Any]:
    pairs, only_a, only_b = match(a, b, tolerance)
    return {name_a: len(a), name_b: len(b), "matched": len(pairs),
            f"share_of_{name_a}_found": round(len(pairs) / len(a), 3) if a else None,
            f"share_of_{name_b}_found": round(len(pairs) / len(b), 3) if b else None,
            f"only_{name_a}": [_fmt(k) for k in only_a], f"only_{name_b}": [_fmt(k) for k in only_b],
            "matched_pairs": [[_fmt(x), _fmt(y)] for x, y in pairs]}


def _fmt(k: Key) -> str:
    return f"{k[0].isoformat()} {k[1].strftime('%H:%M')} {'CE' if k[2] > 0 else 'PE'}"


def candle_end_of_entry(entry: datetime, timeframe: int = 5) -> time:
    """A PAPER trade's entry time -> the end of the candle that produced it: the nearest ``timeframe`` boundary
    (entries are stamped within seconds of the candle close, on either side: 12:14:59.8 and 13:50:02 occur)."""
    secs = entry.hour * 3600 + entry.minute * 60 + entry.second + entry.microsecond / 1e6
    m = round(secs / (60 * timeframe)) * timeframe
    return time(m // 60, m % 60)


__all__ = ["Key", "candle_end_of_entry", "compare", "match"]
