"""Study S7 step 1-3: bucket tables, filter choice on 2022-2024, one test on 2025-2026 (pure).

Inputs are prepared by the composition root (``research/__main__.py``): one
``TradeRow`` per estimated trade (E1 ORB / S1 VWAP+EMA, unchanged) and each
session's condition buckets (``research.day_filter.conditions``). A filter
"SKIP strategy S when condition C is in bucket b" removes S's trades on such
days whose signal candle ends at or after C's known-at time. Nothing else.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

import numpy as np

from research.day_filter.conditions import known_at
from research.day_filter.registration import CONDITIONS, SEED, STRATEGIES, STUDY_VERSION, TEST_YEARS, TRAIN_YEARS
from research.orb_study.stats import summary

DRAWS = 10_000
MAX_REMOVED_SHARE = 0.5
MIN_REMOVED_TRAIN = 30
ESTIMATE = "ESTIMATE: Black-Scholes premiums, not real option prices"

DayBuckets = Mapping[date, Mapping[str, str | None]]


@dataclass(frozen=True)
class TradeRow:
    strategy: str  # ORB | VWAP_EMA
    day: date
    end_minute: int  # signal candle end, minutes after midnight
    net: float  # rupees per lot after costs (ESTIMATE)


@dataclass(frozen=True)
class Candidate:
    strategy: str
    cond: str
    bucket: str

    @property
    def name(self) -> str:
        return f"SKIP {self.strategy} when {self.cond} = {self.bucket}"


def candidates() -> list[Candidate]:
    return [Candidate(s, c, b) for s in STRATEGIES for c, (_, bs) in CONDITIONS.items() for b in bs]


def removed(r: TradeRow, c: Candidate, days: DayBuckets) -> bool:
    """True when the filter removes this trade: same strategy, the day in the bucket, signal at/after known-at."""
    return (r.strategy == c.strategy and (days.get(r.day) or {}).get(c.cond) == c.bucket
            and r.end_minute >= known_at(c.cond))


def _pf_raw(v: Sequence[float]) -> float:
    """Profit factor; +inf with wins and no loss, NaN with neither."""
    w = sum(x for x in v if x > 0)
    lo = -sum(x for x in v if x < 0)
    return w / lo if lo > 0 else (math.inf if w > 0 else math.nan)


def _pf(v: Sequence[float]) -> float | None:
    x = _pf_raw(v)
    return round(x, 3) if math.isfinite(x) else None


def _pf_improves(before: Sequence[float], after: Sequence[float]) -> bool:
    a, b = _pf_raw(before), _pf_raw(after)
    return not math.isnan(a) and not math.isnan(b) and b > a


def _r(x: float, k: int = 2) -> float | None:
    return round(float(x), k) if math.isfinite(x) else None


def evaluate(rows: Sequence[TradeRow], c: Candidate, days: DayBuckets, years: Sequence[int]) -> dict[str, Any]:
    """The candidate on ``rows`` (one strategy, the given years): totals, by year, PF, share removed, means."""
    mine = [r for r in rows if r.strategy == c.strategy and r.day.year in years]
    if not mine:
        return {"n_all": 0}
    gone = [r for r in mine if removed(r, c, days)]
    kept = [r for r in mine if not removed(r, c, days)]
    all_v, kept_v = [r.net for r in mine], [r.net for r in kept]
    by_year = {}
    for y in years:
        ya = [r.net for r in mine if r.day.year == y]
        yr = [r.net for r in gone if r.day.year == y]
        by_year[str(y)] = {"trades": len(ya), "removed": len(yr), "unfiltered": _r(sum(ya)),
                           "filtered": _r(sum(ya) - sum(yr)), "improvement": _r(-sum(yr))}
    mean_all = float(np.mean(all_v))
    mean_kept = float(np.mean(kept_v)) if kept_v else math.nan
    return {"n_all": len(mine), "n_removed": len(gone), "share_removed": _r(len(gone) / len(mine), 3),
            "unfiltered_total": _r(sum(all_v)), "filtered_total": _r(sum(kept_v)), "removed_total": _r(
                sum(r.net for r in gone)), "pf_unfiltered": _pf(all_v), "pf_filtered": _pf(kept_v),
            "pf_improves": _pf_improves(all_v, kept_v),
            "mean_all": _r(mean_all, 2), "mean_kept": _r(mean_kept, 2),
            "mean_removed": _r(float(np.mean([r.net for r in gone])), 2) if gone else None,
            "selectivity": _r(mean_kept - mean_all, 2), "by_year": by_year}


def eligible(ev: Mapping[str, Any]) -> tuple[bool, list[str]]:
    """The pre-registered training eligibility (STUDY_S7 selection_on_train)."""
    why = []
    if not ev.get("n_all"):
        return False, ["no trades"]
    for y in TRAIN_YEARS:
        b = ev["by_year"].get(str(y), {})
        if not (b.get("trades") and (b.get("improvement") or 0.0) > 0):
            why.append(f"not better in {y}")
    if not ev["pf_improves"]:
        why.append("profit factor does not improve")
    if ev["share_removed"] > MAX_REMOVED_SHARE:
        why.append("removes more than half the trades")
    if ev["n_removed"] < MIN_REMOVED_TRAIN:
        why.append(f"removes fewer than {MIN_REMOVED_TRAIN} trades")
    if ev["selectivity"] is None or not ev["selectivity"] > 0:
        why.append("not selective (kept trades not better per trade)")
    return not why, why


def choose(rows: Sequence[TradeRow], days: DayBuckets) -> tuple[dict[str, Candidate | None], list[dict[str, Any]]]:
    """Per strategy, the eligible training candidate with the largest selectivity (at most one each)."""
    screened: list[dict[str, Any]] = []
    best: dict[str, tuple[float, Candidate] | None] = dict.fromkeys(STRATEGIES)
    for c in candidates():
        ev = evaluate(rows, c, days, TRAIN_YEARS)
        ok, why = eligible(ev)
        screened.append({"candidate": c.name, "strategy": c.strategy, "cond": c.cond, "bucket": c.bucket,
                         "eligible": ok, "why_not": why, "train": ev})
        if ok:
            cur = best[c.strategy]
            if cur is None or ev["selectivity"] > cur[0]:
                best[c.strategy] = (ev["selectivity"], c)
    return {s: (b[1] if b else None) for s, b in best.items()}, screened


def joint_bootstrap(rows: Sequence[TradeRow], c: Candidate, days: DayBuckets, *, draws: int = DRAWS,
                    seed: int = SEED) -> tuple[np.ndarray, np.ndarray]:
    """Day-block bootstrap (whole sessions with replacement) of (per-trade improvement, mean kept - mean all)."""
    acc: dict[date, list[float]] = {}
    for r in rows:
        a = acc.setdefault(r.day, [0.0, 0.0, 0.0, 0.0])  # all sum, all n, kept sum, kept n
        a[0] += r.net
        a[1] += 1
        if not removed(r, c, days):
            a[2] += r.net
            a[3] += 1
    arr = np.asarray([acc[d] for d in sorted(acc)])
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(arr), size=(draws, len(arr)))
    s = arr[idx].sum(axis=1)  # draws x 4
    with np.errstate(divide="ignore", invalid="ignore"):
        improvement = (s[:, 2] - s[:, 0]) / s[:, 1]
        selectivity = s[:, 2] / s[:, 3] - s[:, 0] / s[:, 1]
    return improvement, selectivity


def _ci(boot: np.ndarray, alpha: float = 0.05) -> list[float | None]:
    b = boot[np.isfinite(boot)]
    if not b.size:
        return [None, None]
    return [_r(float(np.percentile(b, 100 * alpha / 2)), 2), _r(float(np.percentile(b, 100 * (1 - alpha / 2))), 2)]


def evaluate_on_test(rows: Sequence[TradeRow], c: Candidate, days: DayBuckets, *, n_tested: int) -> dict[str, Any]:
    """The owner's pass rule on 2025-2026, plus the selectivity check and the Bonferroni label."""
    mine = [r for r in rows if r.strategy == c.strategy and r.day.year in TEST_YEARS]
    ev = evaluate(mine, c, days, TEST_YEARS)
    if not ev.get("n_all"):
        return {"evaluation": ev, "verdict": "FAIL", "reason": "no test trades"}
    imp, sel = joint_bootstrap(mine, c, days)
    ci, ci_sel = _ci(imp), _ci(sel)
    ci_bonf = _ci(imp, 0.05 / max(n_tested, 1))
    years_ok = all((ev["by_year"].get(str(y), {}).get("improvement") or 0.0) > 0 for y in TEST_YEARS)
    pf_ok = bool(ev["pf_improves"])
    share_ok = ev["share_removed"] <= MAX_REMOVED_SHARE
    ci_ok = ci[0] is not None and ci[0] > 0
    passed = years_ok and pf_ok and share_ok and ci_ok
    selective = ci_sel[0] is not None and ci_sel[0] > 0
    if not passed:
        verdict = "FAIL"
    elif not selective:
        verdict = "PASS (NOT SELECTIVE)"
    elif ci_bonf[0] is None or ci_bonf[0] <= 0:
        verdict = "WEAK"
    else:
        verdict = "PASS"
    return {"evaluation": ev, "improvement_per_trade": _r(-ev["removed_total"] / ev["n_all"], 2),
            "improvement_ci95": ci, "improvement_ci_bonferroni": ci_bonf, "selectivity_ci95": ci_sel,
            "conditions": {"better_in_2025_and_2026": years_ok, "profit_factor_improves": pf_ok,
                           "removes_at_most_half": share_ok, "ci_excludes_zero": ci_ok},
            "passed_owner_rule": passed, "selective": selective, "verdict": verdict}


def _with_ratio(days: Sequence[date], values: Sequence[float]) -> dict[str, Any]:
    out = summary(days, values)
    aw, al = out.get("avg_win"), out.get("avg_loss")
    out["win_loss_ratio"] = round(aw / -al, 3) if aw and al else None
    return out


def bucket_tables(rows: Sequence[TradeRow], days: DayBuckets) -> dict[str, Any]:
    """Step 1: per strategy x condition x bucket, the trades the bucket's filter would act on (signal at/after
    the known-at time), on train, test and all years; plus the strategy's unfiltered result per split."""
    out: dict[str, Any] = {}
    splits = {"train": TRAIN_YEARS, "test": TEST_YEARS, "all": TRAIN_YEARS + TEST_YEARS}
    for s in STRATEGIES:
        mine = [r for r in rows if r.strategy == s]
        st: dict[str, Any] = {"unfiltered": {k: _with_ratio([r.day for r in mine if r.day.year in ys],
                                                            [r.net for r in mine if r.day.year in ys])
                                             for k, ys in splits.items()}, "conditions": {}}
        for cond, (_, labels) in CONDITIONS.items():
            ka = known_at(cond)
            before = sum(1 for r in mine if r.end_minute < ka)
            per: dict[str, Any] = {"signals_before_known_at": before}
            for b in (*labels, None):
                sel = [r for r in mine if r.end_minute >= ka and (days.get(r.day) or {}).get(cond) == b]
                per[b or "UNKNOWN"] = {k: _with_ratio([r.day for r in sel if r.day.year in ys],
                                                      [r.net for r in sel if r.day.year in ys])
                                       for k, ys in splits.items()}
            st["conditions"][cond] = per
        out[s] = st
    return out


def run(rows: Sequence[TradeRow], days: DayBuckets, *, cuts: Mapping[str, Any],
        data: Mapping[str, Any] | None = None, version: str = STUDY_VERSION) -> dict[str, Any]:
    chosen, screened = choose(rows, days)
    tested = [c for c in chosen.values() if c is not None]
    tests = {c.name: evaluate_on_test(rows, c, days, n_tested=len(tested)) for c in tested}
    sessions_by_split = {"train": sum(1 for d in days if d.year in TRAIN_YEARS),
                         "test": sum(1 for d in days if d.year in TEST_YEARS)}
    return {"study": version, "label": ESTIMATE, "data": dict(data or {}), "cuts": dict(cuts),
            "sessions": sessions_by_split,
            "trades": {s: {"train": sum(1 for r in rows if r.strategy == s and r.day.year in TRAIN_YEARS),
                           "test": sum(1 for r in rows if r.strategy == s and r.day.year in TEST_YEARS)}
                       for s in STRATEGIES},
            "bucket_tables": bucket_tables(rows, days),
            "screened_on_train": screened,
            "candidates_screened": len(screened),
            "candidates_eligible": sum(1 for x in screened if x["eligible"]),
            "chosen": {s: (c.name if c else None) for s, c in chosen.items()},
            "test_2025_2026": tests,
            "filters_tested": len(tested)}


def render_text(rep: Mapping[str, Any]) -> list[str]:
    out = [f"STUDY S7 day filter ({rep['study']}) - {rep['label']}",
           f"sessions {rep['sessions']}  trades {rep['trades']}",
           f"candidates screened {rep['candidates_screened']}, eligible on 2022-2024: {rep['candidates_eligible']}"]
    for s, u in ((s, rep["bucket_tables"][s]["unfiltered"]) for s in STRATEGIES):
        out.append(f"{s} unfiltered: train n={u['train'].get('trades')} mean={u['train'].get('mean')} "
                   f"PF={u['train'].get('profit_factor')} | test n={u['test'].get('trades')} "
                   f"mean={u['test'].get('mean')} PF={u['test'].get('profit_factor')}")
    for x in rep["screened_on_train"]:
        t = x["train"]
        out.append(f"  {x['candidate']:<46} {'ELIGIBLE' if x['eligible'] else 'no':<8} removed {t.get('n_removed')}"
                   f"/{t.get('n_all')} mean_removed={t.get('mean_removed')} selectivity={t.get('selectivity')} "
                   f"{'; '.join(x['why_not'])}")
    out.append(f"chosen: {rep['chosen']}")
    for name, t in rep["test_2025_2026"].items():
        ev = t["evaluation"]
        out.append(f"TEST {name}: {t['verdict']}  removed {ev.get('n_removed')}/{ev.get('n_all')} "
                   f"improvement/trade={t.get('improvement_per_trade')} ci95={t.get('improvement_ci95')} "
                   f"bonf={t.get('improvement_ci_bonferroni')} selectivity_ci95={t.get('selectivity_ci95')} "
                   f"PF {ev.get('pf_unfiltered')} -> {ev.get('pf_filtered')} by_year={ev.get('by_year')}")
    return out


__all__ = ["Candidate", "TradeRow", "bucket_tables", "candidates", "choose", "eligible", "evaluate",
           "joint_bootstrap", "removed", "render_text", "run", "evaluate_on_test"]
