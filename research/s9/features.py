"""S9 decision points, target and features (PREREGISTRATION.md sections 5 and 6).

Pure functions over one prepared session (``research.orb_study.data.Session``:
1-minute arrays indexed from the 09:15 bar, NaN where a minute is missing).
A feature at decision time t reads only bars 0..m, where m is the bar that
ends at t; the target reads bar m + 30. Inside a window a missing minute is
carried forward from the last earlier minute (past data only).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, time

import numpy as np

from research.orb_study.data import Session, bar_index

FEATURES: tuple[str, ...] = ("r5", "r15", "r30", "r60", "ret_open", "gap", "dist_twap", "ema9_slope", "ema21_slope",
                             "atr14", "rv30", "or_width", "or_pos", "tod", "dow", "dte", "vix", "vix_chg")
DECISION_TIMES: tuple[time, ...] = tuple(time(9 + (30 + 15 * k) // 60, (30 + 15 * k) % 60) for k in range(21))
HORIZON = 30  # minutes
OR_BARS = 15  # 09:15 .. 09:29
MIN_RV_RETURNS = 10


@dataclass(frozen=True)
class DecisionRow:
    day: date
    t: time
    m: int  # the bar that ends at t
    spot: float  # close(t)
    spot_after: float  # close(t + 30 min)
    y: int  # 1 if close(t + 30) > close(t)
    ret30: float  # close(t + 30) - close(t), index points
    x: dict[str, float]


def decision_bar(t: time) -> int:
    """The bar that ends at decision time ``t`` (bars are labelled by their start)."""
    return bar_index(t) - 1


def _ffill(a: np.ndarray) -> np.ndarray:
    """Carry each missing value forward from the last earlier one (leading NaNs stay)."""
    out = a.copy()
    idx = np.where(np.isfinite(out), np.arange(out.size), 0)
    np.maximum.accumulate(idx, out=idx)
    filled = out[idx]
    filled[~np.isfinite(out[idx])] = np.nan
    return filled


def _ema(c: np.ndarray, n: int) -> np.ndarray:
    alpha = 2.0 / (n + 1)
    out = np.empty_like(c)
    out[0] = c[0]
    for i in range(1, c.size):
        out[i] = out[i - 1] + alpha * (c[i] - out[i - 1])
    return out


def features_at(s: Session, m: int, *, prev_close: float | None, vix_prev_close: float | None,
                dte: int | None) -> dict[str, float] | None:
    """The features at the close of bar ``m`` (None when one cannot be computed).

    Reads ``s.o / s.h / s.lo / s.c / s.vix`` only up to index ``m``."""
    if m < OR_BARS - 1 or prev_close is None or vix_prev_close is None or dte is None:
        return None
    o0 = float(s.o[0])
    c = _ffill(np.asarray(s.c[: m + 1], dtype=float))
    h, lo = np.asarray(s.h[: m + 1], dtype=float), np.asarray(s.lo[: m + 1], dtype=float)
    if not (math.isfinite(o0) and o0 > 0 and np.isfinite(c).all() and prev_close > 0):
        return None
    cm = float(c[m])
    x: dict[str, float] = {}
    for k in (5, 15, 30, 60):
        base = float(c[m - k]) if m - k >= 0 else o0
        x[f"r{k}"] = math.log(cm / base)
    x["ret_open"] = math.log(cm / o0)
    x["gap"] = math.log(o0 / prev_close)
    typical = (h + lo + np.asarray(s.c[: m + 1], dtype=float)) / 3.0
    twap = float(np.nanmean(typical))
    x["dist_twap"] = math.log(cm / twap)
    for n in (9, 21):
        e = _ema(c, n)
        x[f"ema{n}_slope"] = (float(e[m]) - float(e[m - 5])) / cm * 10_000
    prev_c = np.concatenate(([np.nan], c[:-1]))
    tr = np.fmax(np.fmax(h - lo, np.abs(h - prev_c)), np.abs(lo - prev_c))  # fmax skips a missing term
    window = tr[max(0, m - 13): m + 1]
    window = window[np.isfinite(window)]
    if window.size == 0:
        return None
    x["atr14"] = float(window.mean()) / cm
    rets = np.diff(np.log(c[max(0, m - 30): m + 1]))
    if rets.size < MIN_RV_RETURNS:
        return None
    x["rv30"] = float(np.std(rets, ddof=1))
    or_hi, or_lo = float(np.nanmax(h[:OR_BARS])), float(np.nanmin(lo[:OR_BARS]))
    width = or_hi - or_lo
    x["or_width"] = width / cm
    x["or_pos"] = (cm - or_lo) / width if width > 0 else 0.5
    x["tod"] = float(m + 1)  # minutes from 09:15 to t
    x["dow"] = float(s.day.weekday())
    x["dte"] = float(dte)
    vix = s.vix_at(m)
    if vix is None or not math.isfinite(vix):
        return None
    x["vix"] = float(vix)
    x["vix_chg"] = float(vix) - vix_prev_close
    if not all(math.isfinite(v) for v in x.values()):
        return None
    return x


def decision_rows(s: Session, *, prev_close: float | None, vix_prev_close: float | None,
                  dte: int | None) -> tuple[list[DecisionRow], int]:
    """(the session's decision rows, how many decision points were dropped)."""
    rows: list[DecisionRow] = []
    dropped = 0
    for t in DECISION_TIMES:
        m = decision_bar(t)
        c0, c1 = float(s.c[m]), float(s.c[m + HORIZON])
        x = features_at(s, m, prev_close=prev_close, vix_prev_close=vix_prev_close, dte=dte)
        if x is None or not (math.isfinite(c0) and math.isfinite(c1)):
            dropped += 1
            continue
        rows.append(DecisionRow(s.day, t, m, c0, c1, int(c1 > c0), c1 - c0, x))
    return rows, dropped


__all__ = ["DECISION_TIMES", "FEATURES", "HORIZON", "DecisionRow", "decision_bar", "decision_rows", "features_at"]
