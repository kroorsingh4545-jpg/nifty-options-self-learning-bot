"""S10 measures and the pre-registered pass rule (pure)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import numpy as np

from research.s10.engine import Trade

PASS, FAIL, NO_EFFECT = "PASS", "FAIL", "NO EFFECT"


def max_drawdown(trades: Sequence[Trade]) -> float:
    """Largest fall from a peak of cumulative net Rs; trades in exit-time order, starting at Rs 0."""
    peak = cum = dd = 0.0
    for t in sorted(trades, key=lambda x: (x.exit_at, x.entry_at, x.key)):
        cum += t.net
        peak = max(peak, cum)
        dd = max(dd, peak - cum)
    return round(dd, 2)


def bootstrap_ci(trades: Sequence[Trade], *, draws: int, seed: int, level: float,
                 chunk: int = 500) -> tuple[float | None, float | None]:
    """Day-block bootstrap of mean R: resample the sessions with at least one trade, with replacement;
    mean R of a draw = sum of R / number of trades in the draw; percentile interval."""
    by_day: dict[Any, list[float]] = {}
    for t in trades:
        by_day.setdefault(t.day, []).append(t.r)
    if not by_day:
        return None, None
    days = sorted(by_day)
    sums = np.array([sum(by_day[d]) for d in days])
    counts = np.array([len(by_day[d]) for d in days], dtype=float)
    k = len(days)
    rng = np.random.default_rng(seed)
    means = np.empty(draws)
    done = 0
    while done < draws:  # in chunks: the laptop has little free memory
        n = min(chunk, draws - done)
        idx = rng.integers(0, k, size=(n, k))
        means[done:done + n] = sums[idx].sum(axis=1) / counts[idx].sum(axis=1)
        done += n
    tail = (1 - level) / 2 * 100
    lo, hi = np.percentile(means, [tail, 100 - tail])
    return round(float(lo), 4), round(float(hi), 4)


def summarize(trades: Sequence[Trade], *, draws: int, seed: int, level: float) -> dict[str, Any]:
    n = len(trades)
    wins = sum(1 for t in trades if t.net > 0)
    lo, hi = bootstrap_ci(trades, draws=draws, seed=seed, level=level)
    return {
        "trades": n,
        "sessions": len({t.day for t in trades}),
        "win_rate": round(wins / n, 4) if n else None,
        "mean_r": round(sum(t.r for t in trades) / n, 4) if n else None,
        "ci_low": lo, "ci_high": hi,
        "total_net": round(sum(t.net for t in trades), 2),
        "mean_net": round(sum(t.net for t in trades) / n, 2) if n else None,
        "max_drawdown": max_drawdown(trades),
    }


def verdict(rule: dict[str, Any], base: dict[str, Any], *, same_trades: bool, dd_share_max: float) -> dict[str, Any]:
    """PASS if (a) the CI lower bound of mean R > 0, or (b) max drawdown <= dd_share_max x the current rules'
    with mean R not below theirs; identical trades = NO EFFECT."""
    if same_trades:
        return {"verdict": NO_EFFECT, "a": False, "b": False, "dd_change": 0.0}
    a = rule["ci_low"] is not None and rule["ci_low"] > 0
    bdd, rdd = base["max_drawdown"], rule["max_drawdown"]
    mean_ok = rule["mean_r"] is not None and base["mean_r"] is not None and rule["mean_r"] >= base["mean_r"]
    b = bdd > 0 and rdd <= dd_share_max * bdd + 1e-9 and mean_ok
    return {"verdict": PASS if (a or b) else FAIL, "a": a, "b": b,
            "dd_change": round(rdd / bdd - 1, 4) if bdd > 0 else None}


__all__ = ["FAIL", "NO_EFFECT", "PASS", "bootstrap_ci", "max_drawdown", "summarize", "verdict"]
