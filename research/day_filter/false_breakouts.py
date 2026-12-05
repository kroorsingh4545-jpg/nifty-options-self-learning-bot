"""Study S7 step 2: ORB false breakouts (pure, descriptive; design ``STUDY_S7`` s7.v1).

A breakout is FALSE within ``h`` minutes when a 1-minute close of a bar
closing at signal candle end + 1 .. + h minutes (inside the session) is back
inside the opening range [low, high]. Strength = how far the signal close is
beyond the range, as a share of the range width (instead of the fixed +5
points buffer of the bot's rule).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

import numpy as np

from research.day_filter.conditions import tercile_bucket
from research.day_filter.registration import SEED, TRAIN_YEARS

HORIZONS = (15, 30)
STRENGTH_LABELS = ("WEAK", "MEDIUM", "STRONG")
DRAWS = 10_000


@dataclass(frozen=True)
class Breakout:
    day: date
    direction: int  # +1 CE, -1 PE
    close: float  # signal candle close
    hi: float
    lo: float
    false_by: Mapping[int, bool | None]  # horizon -> back inside? (None: no bar after the signal)
    gap_bucket: str | None = None
    net: float | None = None  # estimated trade result when it was a trade

    @property
    def strength(self) -> float | None:
        w = self.hi - self.lo
        if w <= 0:
            return None
        return (self.close - self.hi) / w if self.direction > 0 else (self.lo - self.close) / w


def back_inside(closes: Sequence[float], hi: float, lo: float) -> bool | None:
    """Any finite close in ``closes`` inside [lo, hi]; None when no finite close exists."""
    seen = False
    for c in closes:
        if c is None or not math.isfinite(c):
            continue
        seen = True
        if lo <= c <= hi:
            return True
    return False if seen else None


def _rates(rows: Sequence[Breakout]) -> dict[str, Any]:
    out: dict[str, Any] = {"n": len(rows)}
    for h in HORIZONS:
        v = [r.false_by.get(h) for r in rows if r.false_by.get(h) is not None]
        out[f"false_{h}m_pct"] = round(100.0 * sum(1 for x in v if x) / len(v), 1) if v else None
    return out


def _rate_diff_boot(a: Sequence[Breakout], b: Sequence[Breakout], h: int) -> dict[str, Any]:
    """Day-block bootstrap of rate(a) - rate(b) in percentage points (sessions resampled jointly)."""
    acc: dict[date, list[float]] = {}
    for grp, rows in ((0, a), (1, b)):
        for r in rows:
            x = r.false_by.get(h)
            if x is None:
                continue
            v = acc.setdefault(r.day, [0.0, 0.0, 0.0, 0.0])
            v[2 * grp] += float(x)
            v[2 * grp + 1] += 1
    if not acc:
        return {"diff_pp": None}
    arr = np.asarray([acc[d] for d in sorted(acc)])
    tot = arr.sum(axis=0)
    if not tot[1] or not tot[3]:
        return {"diff_pp": None}
    rng = np.random.default_rng(SEED)
    s = arr[rng.integers(0, len(arr), size=(DRAWS, len(arr)))].sum(axis=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        boot = 100 * (s[:, 0] / s[:, 1] - s[:, 2] / s[:, 3])
    boot = boot[np.isfinite(boot)]
    diff = 100 * (tot[0] / tot[1] - tot[2] / tot[3])
    return {"diff_pp": round(float(diff), 1), "ci95_pp": [round(float(np.percentile(boot, 2.5)), 1),
                                                          round(float(np.percentile(boot, 97.5)), 1)]}


def _trade_split(rows: Sequence[Breakout], h: int) -> dict[str, Any]:
    out = {}
    for name, want in (("false", True), ("held", False)):
        v = [r.net for r in rows if r.false_by.get(h) is want and r.net is not None]
        out[name] = {"trades": len(v), "mean_net": round(float(np.mean(v)), 1) if v else None,
                     "total_net": round(float(sum(v)), 0) if v else None}
    return out


def history_report(rows: Sequence[Breakout]) -> dict[str, Any]:
    train = [r.strength for r in rows if r.day.year in TRAIN_YEARS and r.strength is not None]
    cuts = (float(np.quantile(train, 1 / 3)), float(np.quantile(train, 2 / 3))) if len(train) >= 3 else None
    by_strength: dict[str, list[Breakout]] = {k: [] for k in STRENGTH_LABELS}
    for r in rows:
        b = tercile_bucket(r.strength, cuts, STRENGTH_LABELS) if cuts else None
        if b:
            by_strength[b].append(r)
    years = sorted({r.day.year for r in rows})
    gaps = sorted({r.gap_bucket for r in rows if r.gap_bucket})
    return {"label": "descriptive; no pass rule",
            "overall": _rates(rows),
            "by_year": {str(y): _rates([r for r in rows if r.day.year == y]) for y in years},
            "strength_cuts_train": [round(c, 4) for c in cuts] if cuts else None,
            "by_strength": {k: _rates(v) for k, v in by_strength.items()},
            "strong_minus_weak_30m": _rate_diff_boot(by_strength["STRONG"], by_strength["WEAK"], 30),
            "strong_minus_weak_15m": _rate_diff_boot(by_strength["STRONG"], by_strength["WEAK"], 15),
            "by_gap": {g: _rates([r for r in rows if r.gap_bucket == g]) for g in gaps},
            "large_minus_small_gap_30m": _rate_diff_boot([r for r in rows if r.gap_bucket == "LARGE"],
                                                         [r for r in rows if r.gap_bucket == "SMALL"], 30),
            "trade_result_30m": _trade_split(rows, 30),
            "trade_result_15m": _trade_split(rows, 15)}


def recorded_report(rows: Sequence[Breakout], strength_cuts: Sequence[float] | None) -> dict[str, Any]:
    out: dict[str, Any] = {"label": "recorded orb_options signals; far too few for a conclusion",
                           "overall": _rates(rows)}
    if strength_cuts:
        cuts = (float(strength_cuts[0]), float(strength_cuts[1]))
        out["by_strength"] = {k: _rates([r for r in rows if tercile_bucket(r.strength, cuts, STRENGTH_LABELS) == k])
                              for k in STRENGTH_LABELS}
    out["signals"] = [{"day": str(r.day), "dir": "CE" if r.direction > 0 else "PE", "close": r.close,
                       "range": [r.lo, r.hi], "strength": None if r.strength is None else round(r.strength, 3),
                       **{f"false_{h}m": r.false_by.get(h) for h in HORIZONS}} for r in rows]
    return out


__all__ = ["HORIZONS", "STRENGTH_LABELS", "Breakout", "back_inside", "history_report", "recorded_report"]
