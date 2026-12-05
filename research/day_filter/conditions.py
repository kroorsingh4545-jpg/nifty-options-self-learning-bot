"""Early-day conditions of study S7 (pure; design ``STUDY_S7`` s7.v1).

Every value uses only what is known at the condition's known-at time: the
previous session's close-checked NIFTY close and VIX close, and the day's own
1-minute bars up to that time (``research.orb_study.data.Session``, bar ``m``
closes at 09:15 + m + 1). Thresholds are relative: the expected daily move EM
(from the previous VIX close) or terciles of the training sessions.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import time

import numpy as np

from research.day_filter.registration import CONDITIONS
from research.orb_study.data import Session, bar_start
from research.regime.indicators import efficiency_ratio
from research.regime.pulse import UNCERTAIN, Cutoffs, pulse
from research.regime.samples import SampleSettings, features_at, session_series

TRADING_DAYS = 252
OR_BARS = 15  # 09:15 .. 09:29
ER_BARS = 30  # 09:15 .. 09:44
VIX_BAR = 14  # the 09:29 bar, closes 09:30
PULSE_BAR = 29  # the 09:44 bar, closes 09:45

TERCILE_CONDITIONS = ("C1_GAP", "C2_OR_WIDTH", "C3_ER30", "C4_VIX_CHANGE")


def known_at(cond: str) -> int:
    """The condition's known-at time in minutes after midnight."""
    hh, mm = (int(x) for x in CONDITIONS[cond][0].split(":"))
    return hh * 60 + mm


@dataclass
class DayFeatures:
    day: object  # date
    prev_close: float | None
    prev_vix: float | None
    em: float | None  # expected daily move, index points
    open: float | None
    gap_ratio: float | None  # |open - previous close| / EM
    or_width_ratio: float | None  # opening-range width / EM
    er30: float | None
    vix_change: float | None  # VIX at 09:30 / previous VIX close - 1
    is_expiry: bool
    pulse_features: dict[str, float] = field(default_factory=dict)

    def value(self, cond: str) -> float | None:
        return {"C1_GAP": self.gap_ratio, "C2_OR_WIDTH": self.or_width_ratio, "C3_ER30": self.er30,
                "C4_VIX_CHANGE": self.vix_change}[cond]


def _ok(x: float | None) -> bool:
    return x is not None and math.isfinite(x)


def expected_move(prev_close: float | None, prev_vix: float | None) -> float | None:
    """EM (points) = previous close x previous VIX / 100 / sqrt(252)."""
    if not (_ok(prev_close) and _ok(prev_vix)) or not prev_close or not prev_vix or prev_close <= 0 or prev_vix <= 0:
        return None
    return prev_close * prev_vix / 100.0 / math.sqrt(TRADING_DAYS)


def day_features(s: Session, prev_close: float | None, prev_vix: float | None, *, is_expiry: bool,
                 settings: SampleSettings) -> DayFeatures:
    em = expected_move(prev_close, prev_vix)
    op = float(s.o[0]) if np.isfinite(s.o[0]) else None
    gap = abs(op - prev_close) / em if em and op is not None and prev_close is not None else None
    width = None
    if em and np.isfinite(s.c[:OR_BARS]).all():
        width = (float(np.max(s.h[:OR_BARS])) - float(np.min(s.lo[:OR_BARS]))) / em
    er = None
    if np.isfinite(s.c[:ER_BARS]).all():
        v = float(efficiency_ratio(s.c[:ER_BARS], ER_BARS - 1)[ER_BARS - 1])
        er = v if math.isfinite(v) else None
    vix_change = None
    v0930 = s.vix[:VIX_BAR + 1]
    ok = np.flatnonzero(np.isfinite(v0930))
    if ok.size and _ok(prev_vix) and prev_vix:
        vix_change = float(v0930[ok[-1]]) / prev_vix - 1.0
    pf: dict[str, float] = {}
    if s.present(PULSE_BAR):
        bars = {bar_start(m): (float(s.o[m]), float(s.h[m]), float(s.lo[m]), float(s.c[m]))
                for m in range(PULSE_BAR + 1) if s.present(m)}
        ser = session_series(bars, settings)
        pf = features_at(ser, ser["index"][bar_start(PULSE_BAR)])
    return DayFeatures(s.day, prev_close, prev_vix, em, op, gap, width, er, vix_change, is_expiry, pf)


def tercile_cuts(values: Sequence[float | None]) -> tuple[float, float]:
    """The 33.3 % and 66.7 % quantiles of the finite values (the training cut points)."""
    v = np.asarray([x for x in values if _ok(x)], dtype=float)
    if v.size < 3:
        raise ValueError("too few training values for tercile cut points")
    return float(np.quantile(v, 1 / 3)), float(np.quantile(v, 2 / 3))


def tercile_bucket(x: float | None, cuts: tuple[float, float], labels: Sequence[str]) -> str | None:
    if not _ok(x):
        return None
    assert x is not None
    return labels[0] if x <= cuts[0] else (labels[1] if x <= cuts[1] else labels[2])


@dataclass(frozen=True)
class Cuts:
    """Everything fitted on the training sessions."""

    terciles: Mapping[str, tuple[float, float]]
    pulse: Cutoffs | None


def buckets(f: DayFeatures, cuts: Cuts) -> dict[str, str | None]:
    """The day's bucket per condition (None = UNKNOWN: never skips)."""
    out: dict[str, str | None] = {c: tercile_bucket(f.value(c), cuts.terciles[c], CONDITIONS[c][1])
                                  for c in TERCILE_CONDITIONS}
    label = None
    if cuts.pulse is not None and f.pulse_features:
        lab = pulse(f.pulse_features, cuts.pulse).label
        label = None if lab == UNCERTAIN else lab
    out["C3_PULSE"] = label
    out["C5_EXPIRY"] = "EXPIRY" if f.is_expiry else "OTHER"
    return out


def minutes_of(t: time) -> int:
    return t.hour * 60 + t.minute


__all__ = ["ER_BARS", "OR_BARS", "PULSE_BAR", "TERCILE_CONDITIONS", "VIX_BAR", "Cuts", "DayFeatures", "buckets",
           "day_features", "expected_move", "known_at", "minutes_of", "tercile_bucket", "tercile_cuts"]
