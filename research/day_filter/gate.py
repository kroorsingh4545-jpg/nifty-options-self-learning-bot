"""Study S7 step 3: the day-filter SHADOW gate (pure; research only).

``decide`` turns a day's condition buckets and the chosen filters into ALLOW /
SKIP per strategy, with reasons and the time from which a SKIP applies. It is
a "would have skipped" record for the shadow period: nothing here can place,
block, size or change an order, and the bot never imports research.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date

from research.day_filter.conditions import known_at
from research.day_filter.registration import CONDITIONS, STRATEGIES

ALLOW, SKIP = "ALLOW", "SKIP"


@dataclass(frozen=True)
class FilterSpec:
    strategy: str  # ORB | VWAP_EMA
    cond: str
    bucket: str

    def __post_init__(self) -> None:
        if self.strategy not in STRATEGIES:
            raise ValueError(f"unknown strategy {self.strategy!r}")
        if self.cond not in CONDITIONS or self.bucket not in CONDITIONS[self.cond][1]:
            raise ValueError(f"unknown condition / bucket {self.cond!r} / {self.bucket!r}")


@dataclass(frozen=True)
class Decision:
    strategy: str
    verdict: str  # ALLOW | SKIP
    from_time: str | None  # HH:MM from which new entries would be skipped
    reasons: tuple[str, ...] = field(default_factory=tuple)


def decide(day: date, buckets: Mapping[str, str | None], filters: Sequence[FilterSpec],
           now_minute: int | None = None) -> dict[str, Decision]:
    """ALLOW / SKIP per strategy. A filter acts only once its condition is known (``now_minute`` at or after
    the known-at time; None = end of the early window, every condition known). An UNKNOWN condition never skips.
    """
    out: dict[str, Decision] = {}
    for s in STRATEGIES:
        reasons: list[str] = []
        hits: list[FilterSpec] = []
        for f in (f for f in filters if f.strategy == s):
            b = buckets.get(f.cond)
            if now_minute is not None and now_minute < known_at(f.cond):
                reasons.append(f"{f.cond} not known yet (at {CONDITIONS[f.cond][0]})")
            elif b is None:
                reasons.append(f"{f.cond} UNKNOWN: allow")
            elif b == f.bucket:
                hits.append(f)
                reasons.append(f"{f.cond} = {b}: skip new {s} entries from {CONDITIONS[f.cond][0]}")
            else:
                reasons.append(f"{f.cond} = {b} (skip only on {f.bucket})")
        if hits:
            first = min(hits, key=lambda f: known_at(f.cond))
            out[s] = Decision(s, SKIP, CONDITIONS[first.cond][0], tuple(reasons))
        else:
            out[s] = Decision(s, ALLOW, None, tuple(reasons) or ("no filter for this strategy",))
    return out


def render(day: date, decisions: Mapping[str, Decision], buckets: Mapping[str, str | None]) -> list[str]:
    out = [f"S7 shadow day gate {day} (would-have-skipped record only; never blocks a trade)",
           "conditions: " + ", ".join(f"{c}={buckets.get(c) or 'UNKNOWN'}" for c in CONDITIONS)]
    for s, d in decisions.items():
        out.append(f"  {s:<9} {d.verdict}" + (f" from {d.from_time}" if d.from_time else "") + ": "
                   + "; ".join(d.reasons))
    return out


__all__ = ["ALLOW", "SKIP", "Decision", "FilterSpec", "decide", "render"]
