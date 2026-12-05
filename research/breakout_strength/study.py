"""Study S8: weak vs strong ORB breakouts (pure; design ``STUDY_S8`` s8.v1).

One ``SRow`` per estimated ORB trade (the S7 v2 trades). A candidate skips
every signal whose breakout strength is at or below a cut (a quantile of the
2022-2024 strengths). The primary metric is the per-trade result after costs
of the KEPT trades, never the total.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

import numpy as np

from research.breakout_strength.registration import QUANTILES, SEED, STUDY_VERSION, TEST_YEARS, TRAIN_YEARS
from research.orb_study.stats import summary

DRAWS = 10_000
MAX_REMOVED_SHARE = 0.5
MIN_REMOVED_TRAIN = 30
TERCILES = ("WEAK", "MEDIUM", "STRONG")
ESTIMATE = "ESTIMATE: Black-Scholes premiums, not real option prices"


@dataclass(frozen=True)
class SRow:
    day: date
    net: float  # rupees per lot after costs (ESTIMATE)
    strength: float | None  # close beyond the range / range width
    false_by: Mapping[int, bool | None]  # back inside the range within 15 / 30 minutes


def skipped(r: SRow, cut: float) -> bool:
    return r.strength is not None and r.strength <= cut


def _r(x: float, k: int = 2) -> float | None:
    return round(float(x), k) if math.isfinite(x) else None


def _pf_raw(v: Sequence[float]) -> float:
    w = sum(x for x in v if x > 0)
    lo = -sum(x for x in v if x < 0)
    return w / lo if lo > 0 else (math.inf if w > 0 else math.nan)


def _mean(v: Sequence[float]) -> float:
    return float(np.mean(v)) if len(v) else math.nan


def train_cuts(rows: Sequence[SRow]) -> dict[str, float]:
    s = [r.strength for r in rows if r.day.year in TRAIN_YEARS and r.strength is not None]
    if len(s) < 10:
        raise ValueError("too few training strengths")
    return {f"q{round(100 * q)}": float(np.quantile(s, q)) for q in QUANTILES}


def evaluate(rows: Sequence[SRow], cut: float, years: Sequence[int]) -> dict[str, Any]:
    mine = [r for r in rows if r.day.year in years]
    if not mine:
        return {"n_all": 0}
    kept = [r for r in mine if not skipped(r, cut)]
    gone = [r for r in mine if skipped(r, cut)]
    all_v, kept_v = [r.net for r in mine], [r.net for r in kept]
    by_year = {}
    for y in years:
        ya = [r.net for r in mine if r.day.year == y]
        yk = [r.net for r in kept if r.day.year == y]
        by_year[str(y)] = {"trades": len(ya), "kept": len(yk), "mean_all": _r(_mean(ya)), "mean_kept": _r(_mean(yk)),
                           "kept_minus_all": _r(_mean(yk) - _mean(ya))}
    pf0, pf1 = _pf_raw(all_v), _pf_raw(kept_v)
    return {"n_all": len(mine), "n_removed": len(gone), "share_removed": _r(len(gone) / len(mine), 3),
            "mean_all": _r(_mean(all_v)), "mean_kept": _r(_mean(kept_v)), "mean_removed": _r(_mean([r.net for r in
                                                                                                    gone])),
            "kept_minus_all": _r(_mean(kept_v) - _mean(all_v)),
            "pf_all": _r(pf0, 3), "pf_kept": _r(pf1, 3), "pf_improves": bool(math.isfinite(pf0) and pf1 > pf0),
            "total_all": _r(sum(all_v)), "total_kept": _r(sum(kept_v)), "by_year": by_year}


def eligible(ev: Mapping[str, Any]) -> tuple[bool, list[str]]:
    """STUDY_S8 selection_on_train."""
    if not ev.get("n_all"):
        return False, ["no trades"]
    why = []
    for y in TRAIN_YEARS:
        d = (ev["by_year"].get(str(y)) or {}).get("kept_minus_all")
        if d is None or not d > 0:
            why.append(f"kept trades not better per trade in {y}")
    if not ev["pf_improves"]:
        why.append("profit factor does not improve")
    if ev["share_removed"] > MAX_REMOVED_SHARE:
        why.append("removes more than half the trades")
    if ev["n_removed"] < MIN_REMOVED_TRAIN:
        why.append(f"removes fewer than {MIN_REMOVED_TRAIN} trades")
    return not why, why


def _day_arrays(rows: Sequence[SRow], cut: float) -> np.ndarray:
    acc: dict[date, list[float]] = {}
    for r in rows:
        a = acc.setdefault(r.day, [0.0, 0.0, 0.0, 0.0])  # all sum, all n, kept sum, kept n
        a[0] += r.net
        a[1] += 1
        if not skipped(r, cut):
            a[2] += r.net
            a[3] += 1
    return np.asarray([acc[d] for d in sorted(acc)])


def _boot(arr: np.ndarray, seed: int = SEED) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return arr[rng.integers(0, len(arr), size=(DRAWS, len(arr)))].sum(axis=1)


def _ci(b: np.ndarray) -> list[float | None]:
    b = b[np.isfinite(b)]
    return [_r(float(np.percentile(b, 2.5))), _r(float(np.percentile(b, 97.5)))] if b.size else [None, None]


def evaluate_on_test(rows: Sequence[SRow], cut: float) -> dict[str, Any]:
    """The pre-registered pass rule on 2025-2026 and the profitable label."""
    mine = [r for r in rows if r.day.year in TEST_YEARS]
    ev = evaluate(mine, cut, TEST_YEARS)
    if not ev.get("n_all"):
        return {"evaluation": ev, "verdict": "FAIL", "reason": "no test trades"}
    s = _boot(_day_arrays(mine, cut))
    with np.errstate(divide="ignore", invalid="ignore"):
        kept_mean = s[:, 2] / s[:, 3]
        diff = kept_mean - s[:, 0] / s[:, 1]
    ci_diff, ci_kept = _ci(diff), _ci(kept_mean)
    years_ok = all(((ev["by_year"].get(str(y)) or {}).get("kept_minus_all") or 0.0) > 0 for y in TEST_YEARS)
    share_ok = ev["share_removed"] <= MAX_REMOVED_SHARE
    ci_ok = ci_diff[0] is not None and ci_diff[0] > 0
    passed = years_ok and ev["pf_improves"] and share_ok and ci_ok
    profitable = ci_kept[0] is not None and ci_kept[0] > 0
    verdict = "FAIL" if not passed else ("PASS AND PROFITABLE" if profitable else "PASS (STILL LOSING)")
    return {"evaluation": ev, "kept_minus_all_ci95": ci_diff, "kept_mean_ci95": ci_kept,
            "conditions": {"kept_better_per_trade_2025_and_2026": years_ok, "profit_factor_improves": ev["pf_improves"],
                           "removes_at_most_half": share_ok, "ci_excludes_zero": ci_ok},
            "passed": passed, "kept_reliably_profitable": profitable, "verdict": verdict}


def _with_ratio(rows: Sequence[SRow]) -> dict[str, Any]:
    out = summary([r.day for r in rows], [r.net for r in rows])
    aw, al = out.get("avg_win"), out.get("avg_loss")
    out["win_loss_ratio"] = round(aw / -al, 3) if aw and al else None
    for h in (15, 30):
        v = [r.false_by.get(h) for r in rows if r.false_by.get(h) is not None]
        out[f"back_inside_{h}m_pct"] = round(100.0 * sum(1 for x in v if x) / len(v), 1) if v else None
    return out


def tercile_of(x: float | None, cuts: tuple[float, float]) -> str | None:
    if x is None:
        return None
    return TERCILES[0] if x <= cuts[0] else (TERCILES[1] if x <= cuts[1] else TERCILES[2])


def strong_minus_weak(rows: Sequence[SRow], cuts: tuple[float, float]) -> dict[str, Any]:
    """Mean per trade STRONG - WEAK with a day-block bootstrap (sessions resampled jointly)."""
    acc: dict[date, list[float]] = {}
    for r in rows:
        t = tercile_of(r.strength, cuts)
        if t not in ("WEAK", "STRONG"):
            continue
        a = acc.setdefault(r.day, [0.0, 0.0, 0.0, 0.0])
        k = 0 if t == "STRONG" else 2
        a[k] += r.net
        a[k + 1] += 1
    if not acc:
        return {"diff": None}
    arr = np.asarray([acc[d] for d in sorted(acc)])
    tot = arr.sum(axis=0)
    if not tot[1] or not tot[3]:
        return {"diff": None}
    s = _boot(arr)
    with np.errstate(divide="ignore", invalid="ignore"):
        b = s[:, 0] / s[:, 1] - s[:, 2] / s[:, 3]
    return {"diff": _r(tot[0] / tot[1] - tot[2] / tot[3]), "ci95": _ci(b), "strong_n": int(tot[1]),
            "weak_n": int(tot[3])}


def run(rows: Sequence[SRow], *, data: Mapping[str, Any] | None = None) -> dict[str, Any]:
    cuts = train_cuts(rows)
    train_s = [r.strength for r in rows if r.day.year in TRAIN_YEARS and r.strength is not None]
    terc = (float(np.quantile(train_s, 1 / 3)), float(np.quantile(train_s, 2 / 3)))
    screened, best = [], None
    for name, cut in cuts.items():
        ev = evaluate(rows, cut, TRAIN_YEARS)
        ok, why = eligible(ev)
        screened.append({"candidate": f"SKIP strength <= {name} ({cut:.4f})", "cut": cut, "eligible": ok,
                         "why_not": why, "train": ev})
        if ok and (best is None or ev["kept_minus_all"] > best[1]):
            best = (name, ev["kept_minus_all"], cut)
    test = evaluate_on_test(rows, best[2]) if best else None
    splits = {"train": TRAIN_YEARS, "test": TEST_YEARS}
    by_tercile = {k: {t: _with_ratio([r for r in rows if r.day.year in ys and tercile_of(r.strength, terc) == t])
                      for t in TERCILES} for k, ys in splits.items()}
    return {"study": STUDY_VERSION, "label": ESTIMATE, "data": dict(data or {}),
            "trades": {k: sum(1 for r in rows if r.day.year in ys) for k, ys in splits.items()},
            "unfiltered": {k: _with_ratio([r for r in rows if r.day.year in ys]) for k, ys in splits.items()},
            "quantile_cuts_train": {k: round(v, 4) for k, v in cuts.items()},
            "tercile_cuts_train": [round(x, 4) for x in terc],
            "screened_on_train": screened,
            "chosen": None if best is None else f"SKIP strength <= {best[0]} ({best[2]:.4f})",
            "test_2025_2026": test,
            "by_tercile": by_tercile,
            "strong_minus_weak_test": strong_minus_weak([r for r in rows if r.day.year in TEST_YEARS], terc),
            "strong_minus_weak_train": strong_minus_weak([r for r in rows if r.day.year in TRAIN_YEARS], terc)}


def render_text(rep: Mapping[str, Any]) -> list[str]:
    out = [f"STUDY S8 breakout strength ({rep['study']}) - {rep['label']}", f"trades {rep['trades']}"]
    for k, u in rep["unfiltered"].items():
        out.append(f"unfiltered {k}: n={u.get('trades')} mean={u.get('mean')} PF={u.get('profit_factor')}")
    for x in rep["screened_on_train"]:
        t = x["train"]
        out.append(f"  {x['candidate']:<34} {'ELIGIBLE' if x['eligible'] else 'no':<8} removed {t['n_removed']}"
                   f"/{t['n_all']} kept_mean={t['mean_kept']} all_mean={t['mean_all']} "
                   f"kept-all={t['kept_minus_all']} {'; '.join(x['why_not'])}")
    out.append(f"chosen: {rep['chosen']}")
    t = rep["test_2025_2026"]
    if t:
        ev = t["evaluation"]
        out.append(f"TEST: {t['verdict']} removed {ev['n_removed']}/{ev['n_all']} kept_mean={ev['mean_kept']} "
                   f"all_mean={ev['mean_all']} kept-all={ev['kept_minus_all']} ci95={t['kept_minus_all_ci95']} "
                   f"kept_mean_ci95={t['kept_mean_ci95']} PF {ev['pf_all']} -> {ev['pf_kept']} "
                   f"by_year={ev['by_year']} conditions={t['conditions']}")
    for k, v in rep["by_tercile"].items():
        out.append(f"{k}: " + " | ".join(f"{t} n={x.get('trades')} mean={x.get('mean')} PF={x.get('profit_factor')} "
                                          f"back30={x.get('back_inside_30m_pct')}%" for t, x in v.items()))
    out.append(f"STRONG-WEAK train {rep['strong_minus_weak_train']}  test {rep['strong_minus_weak_test']}")
    return out


__all__ = ["SRow", "eligible", "evaluate", "evaluate_on_test", "render_text", "run", "skipped", "strong_minus_weak",
           "tercile_of", "train_cuts"]
