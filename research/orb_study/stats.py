"""Metrics and the pre-registered pass rule of ORB study E1 (pure).

Pass rule (``STUDY_E1["pass_rule"]``), on per-trade results (rupees per lot
after costs, or a paired per-trade difference): (1) mean > 0; (2) mean > 0 in
at least 3 of the 4 calendar years 2022-2025; (3) the day-block bootstrap 95 %
percentile interval of the mean excludes zero. A pass whose Bonferroni
interval (alpha = 0.05 / number of tests run) includes zero is WEAK.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import date
from typing import Any

import numpy as np

SEED = 20261121
DRAWS = 10_000
TEST_YEARS = (2022, 2023, 2024, 2025)
MIN_YEARS = 3


def _r(x: float, k: int = 2) -> float | None:
    return None if x is None or not math.isfinite(x) else round(float(x), k)


def basic(values: Sequence[float]) -> dict[str, Any]:
    v = np.asarray(values, dtype=float)
    n = int(v.size)
    if not n:
        return {"trades": 0}
    wins, losses = v[v > 0], v[v < 0]
    n_win, n_loss = int(wins.size), int(losses.size)
    pf = float(np.sum(wins)) / -float(np.sum(losses)) if n_loss else math.inf
    return {"trades": n, "total": _r(float(np.sum(v))), "mean": _r(float(np.mean(v)), 3),
            "win_rate": _r(100.0 * n_win / n, 1), "profit_factor": _r(pf, 3) if math.isfinite(pf) else None,
            "avg_win": _r(float(np.mean(wins))) if n_win else None,
            "avg_loss": _r(float(np.mean(losses))) if n_loss else None}


def daily(days: Sequence[date], values: Sequence[float]) -> tuple[list[date], np.ndarray, np.ndarray]:
    """(sorted days, sum per day, trades per day)."""
    acc: dict[date, list[float]] = {}
    for d, x in zip(days, values, strict=True):
        acc.setdefault(d, []).append(float(x))
    ds = sorted(acc)
    return ds, np.asarray([sum(acc[d]) for d in ds]), np.asarray([len(acc[d]) for d in ds], dtype=float)


def max_drawdown(day_sums: np.ndarray) -> float:
    if not day_sums.size:
        return 0.0
    cum = np.cumsum(day_sums)
    peak = np.maximum.accumulate(np.concatenate([[0.0], cum]))[1:]
    return float(np.max(peak - cum))


def top_share(day_sums: np.ndarray, share: float = 0.10) -> float | None:
    """Share of the total result that came from the best ``share`` of days."""
    total = float(day_sums.sum())
    if not day_sums.size or total <= 0:
        return None
    k = max(1, math.ceil(share * day_sums.size))
    return float(np.sort(day_sums)[::-1][:k].sum() / total)


def summary(days: Sequence[date], values: Sequence[float]) -> dict[str, Any]:
    """``basic`` overall and by year, max drawdown, top-10 % day share."""
    out = basic(values)
    ds, sums, _ = daily(days, values)
    out["max_drawdown"] = _r(max_drawdown(sums))
    ts = top_share(sums)
    out["top10pct_days_share"] = _r(ts, 3) if ts is not None else None
    years = sorted({d.year for d in days})
    out["by_year"] = {str(y): basic([x for d, x in zip(days, values, strict=True) if d.year == y]) for y in years}
    return out


def drawdown_spells(day_sums: np.ndarray) -> dict[str, Any]:
    """Depth AND duration of the equity drawdowns of a daily P&L series (one entry per session, oldest first).

    A spell starts on the first session below the running peak and ends on the session that regains the peak
    (counted in the spell); a spell still open at the end runs to the last session. Durations are in sessions.
    ``max_drawdown`` equals ``max_drawdown(day_sums)``."""
    v = np.asarray(day_sums, dtype=float)
    out: dict[str, Any] = {"max_drawdown": 0.0, "longest_days": 0, "deepest_spell_days": 0, "spells": 0,
                           "underwater_at_end_days": 0}
    if not v.size:
        return out
    cum = np.cumsum(v)
    peak = 0.0
    start: int | None = None
    depth = 0.0
    spells: list[tuple[int, float]] = []  # (length, depth)
    for i, x in enumerate(cum):
        if x >= peak - 1e-9:
            if start is not None:
                spells.append((i - start + 1, depth))
                start, depth = None, 0.0
            peak = max(peak, float(x))
        else:
            if start is None:
                start = i
            depth = max(depth, peak - float(x))
    if start is not None:
        spells.append((len(cum) - start, depth))
        out["underwater_at_end_days"] = len(cum) - start
    if spells:
        deepest = max(spells, key=lambda s: (s[1], s[0]))
        out.update(max_drawdown=_r(deepest[1]), longest_days=max(s[0] for s in spells),
                   deepest_spell_days=deepest[0], spells=len(spells))
    return out


WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def weekday_key(d: date) -> str:
    return WEEKDAYS[d.weekday()]


def dte_key(dte: int | None) -> str:
    """Days-to-expiry bucket: 0, 1, 2, 3, 4+ (trading sessions to the expiry); 'n/a' when unknown."""
    if dte is None or dte < 0:
        return "n/a"
    return str(dte) if dte < 4 else "4+"


def tercile_cuts(values: Sequence[float]) -> tuple[float, float]:
    """The 1/3 and 2/3 quantiles: fit them on TRAINING data only and reuse them on the test data."""
    v = np.asarray([x for x in values if x is not None and math.isfinite(x)], dtype=float)
    if not v.size:
        raise ValueError("no finite values to cut")
    return float(np.quantile(v, 1 / 3)), float(np.quantile(v, 2 / 3))


def tercile_key(x: float | None, cuts: tuple[float, float]) -> str:
    if x is None or not math.isfinite(x):
        return "n/a"
    return "LOW" if x <= cuts[0] else ("MID" if x <= cuts[1] else "HIGH")


def grouped(keys: Sequence[str], values: Sequence[float], days: Sequence[date] | None = None) -> dict[str, Any]:
    """``basic`` per key (with the max drawdown of each group's daily sums when ``days`` is given)."""
    groups: dict[str, list[int]] = {}
    for i, k in enumerate(keys):
        groups.setdefault(k, []).append(i)
    out: dict[str, Any] = {}
    for k in sorted(groups):
        idx = groups[k]
        row = basic([values[i] for i in idx])
        if days is not None:
            _, sums, _ = daily([days[i] for i in idx], [values[i] for i in idx])
            row["max_drawdown"] = _r(max_drawdown(sums))
        out[k] = row
    return out


def breakdowns(days: Sequence[date], values: Sequence[float], *, dte: Sequence[int | None] | None = None,
               vix: Sequence[float | None] | None = None,
               vix_cuts: tuple[float, float] | None = None) -> dict[str, Any]:
    """Drawdown depth and duration, then per-weekday, per-DTE and per-VIX-tercile results of per-trade values.
    ``vix_cuts`` must come from training data (``tercile_cuts``); without it the VIX breakdown is omitted."""
    if len(days) != len(values):
        raise ValueError("one day per value")
    _, sums, _ = daily(days, values)
    out: dict[str, Any] = {"drawdown": drawdown_spells(sums),
                           "by_weekday": grouped([weekday_key(d) for d in days], values, days)}
    if dte is not None:
        out["by_dte"] = grouped([dte_key(x) for x in dte], values, days)
    if vix is not None and vix_cuts is not None:
        out["vix_cuts"] = [_r(vix_cuts[0], 3), _r(vix_cuts[1], 3)]
        out["by_vix_tercile"] = grouped([tercile_key(x, vix_cuts) for x in vix], values, days)
    return out


def bootstrap_means(days: Sequence[date], values: Sequence[float], *, draws: int = DRAWS,
                    seed: int = SEED) -> np.ndarray:
    """Day-block bootstrap of the mean per trade."""
    _, sums, counts = daily(days, values)
    if not sums.size:
        return np.asarray([])
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, sums.size, size=(draws, sums.size))
    return np.asarray(sums[idx].sum(axis=1) / counts[idx].sum(axis=1))


def pass_rule(days: Sequence[date], values: Sequence[float], *, draws: int = DRAWS, seed: int = SEED) -> dict[str, Any]:
    """The three pre-registered conditions; ``bonferroni`` is filled in later (``apply_bonferroni``)."""
    v = np.asarray(values, dtype=float)
    if not v.size:
        return {"n": 0, "passed": False, "reason": "no trades"}
    year_means = {}
    for y in TEST_YEARS:
        sel = [x for d, x in zip(days, values, strict=True) if d.year == y]
        year_means[str(y)] = _r(float(np.mean(sel)), 3) if sel else None
    good_years = sum(1 for m in year_means.values() if m is not None and m > 0)
    boot = bootstrap_means(days, values, draws=draws, seed=seed)
    lo, hi = (float(np.percentile(boot, 2.5)), float(np.percentile(boot, 97.5)))
    mean = float(v.mean())
    c1, c2, c3 = mean > 0, good_years >= MIN_YEARS, lo > 0
    return {"n": int(v.size), "mean": _r(mean, 3), "ci95": [_r(lo, 3), _r(hi, 3)], "year_means": year_means,
            "positive_years": good_years, "after_costs_positive": c1, "years_ok": c2, "ci_excludes_zero": c3,
            "passed": bool(c1 and c2 and c3), "_boot": boot}


def apply_bonferroni(tests: dict[str, dict[str, Any]], alpha: float = 0.05) -> int:
    """Adds the Bonferroni interval and the WEAK / PASS / FAIL verdict to every test; returns the count."""
    m = sum(1 for t in tests.values() if t.get("n"))
    a = alpha / max(m, 1)
    for t in tests.values():
        boot = t.pop("_boot", None)
        if not t.get("n") or boot is None or not len(boot):
            t["verdict"] = "FAIL"
            continue
        lo, hi = float(np.percentile(boot, 100 * a / 2)), float(np.percentile(boot, 100 * (1 - a / 2)))
        t["ci_bonferroni"] = [_r(lo, 3), _r(hi, 3)]
        t["verdict"] = ("PASS" if lo > 0 else "WEAK") if t["passed"] else "FAIL"
    return m


__all__ = ["DRAWS", "SEED", "TEST_YEARS", "WEEKDAYS", "apply_bonferroni", "basic", "bootstrap_means", "breakdowns",
           "daily", "drawdown_spells", "dte_key", "grouped", "max_drawdown", "pass_rule", "summary", "tercile_cuts",
           "tercile_key", "top_share", "weekday_key"]
