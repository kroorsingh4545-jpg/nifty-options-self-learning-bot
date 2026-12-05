"""Study T1: the research option pricer against recorded option mids (pure; design STUDY_T1 t1.v1).

The composition root (``python -m research pricer-check``) builds one
``Sample`` per (session, checkpoint, recorded contract) with the E1 ``Pricer``
composed exactly as ``orb-study`` does; everything here is arithmetic on
those samples: buckets, the day-block bootstrap of the bucket median of
log(model / mid), verdicts, the candidate IV-scale correction (fitted on the
early sessions, tested once on the later ones) and descriptive tables.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, time
from typing import Any

import numpy as np

from research.pricer_check.registration import (
    BAND,
    DRAWS,
    DTE_BUCKETS,
    FIT_LAST_SESSION,
    KEY_DTE,
    MAX_SPREAD_SHARE,
    MIN_MID,
    MIN_SAMPLES,
    MIN_SESSIONS,
    MONEYNESS,
    SEED,
    STUDY_VERSION,
)
from volatility.options import price_var

LOT = 65
MORNING = (time(9, 20), time(10, 0))
AFTERNOON = (time(13, 30), time(15, 0))


@dataclass(frozen=True)
class Sample:
    day: date
    at: time
    expiry: date
    dte: int
    strike: float
    call: bool
    spot: float
    vix: float
    bid: float
    ask: float
    feed_delta: float | None
    model: float  # Pricer.value at the checkpoint
    var: float  # the pricer's total implied variance at the checkpoint (to re-price with a scaled IV)
    years: float
    r: float
    q: float
    moneyness: str | None  # MONEYNESS bucket, None = outside every bucket

    @property
    def mid(self) -> float:
        return (self.bid + self.ask) / 2

    @property
    def log_error(self) -> float:
        return math.log(self.model / self.mid)

    def priced(self, k: float) -> float:
        """The model price with the IV scaled by ``k`` (variance by k**2)."""
        return price_var(self.spot, self.strike, self.var * k * k, self.years, self.r, self.q, self.call)


def quote_ok(bid: float | None, ask: float | None) -> bool:
    """The registered quote filter: bid > 0, ask >= bid, mid >= MIN_MID, spread <= MAX_SPREAD_SHARE of the mid."""
    if bid is None or ask is None or bid <= 0 or ask < bid:
        return False
    mid = (bid + ask) / 2
    return mid >= MIN_MID and (ask - bid) / mid <= MAX_SPREAD_SHARE


def atm_strike(strikes: Iterable[float], spot: float) -> float | None:
    """The listed strike nearest the spot; a tie goes to the lower strike."""
    s = sorted(set(strikes))
    return min(s, key=lambda k: (abs(k - spot), k)) if s else None


def moneyness(call: bool, strike: float, atm: float | None, feed_delta: float | None) -> str | None:
    if atm is not None and strike == atm:
        return "ATM"
    if feed_delta is None or not math.isfinite(feed_delta):
        return None
    d = abs(feed_delta)
    side = "CALL" if call else "PUT"
    if 0.20 <= d < 0.30:
        return f"{side}_20_30"
    if 0.10 <= d < 0.20:
        return f"{side}_10_20"
    return None


def dte_bucket(dte: int) -> str:
    return str(dte) if dte < 4 else "4+"


def dte_group(dte: int) -> str:
    """Correction groups: 0, 1, 2+."""
    return str(dte) if dte < 2 else "2+"


def implied_scale(s: Sample, *, lo: float = 0.05, hi: float = 10.0, iters: int = 80) -> float | None:
    """k such that ``s.priced(k)`` equals the mid (bisection; the price rises with k); None outside the range."""
    target = s.mid
    if s.var <= 0 or not (s.priced(lo) <= target <= s.priced(hi)):
        return None
    a, b = lo, hi
    for _ in range(iters):
        m = 0.5 * (a + b)
        if s.priced(m) < target:
            a = m
        else:
            b = m
    return 0.5 * (a + b)


# ---------------------------------------------------------------------- #
# Statistics
# ---------------------------------------------------------------------- #
def boot_median(days: Sequence[date], values: Sequence[float], *, draws: int = DRAWS,
                seed: int = SEED) -> tuple[float, float] | None:
    """Day-block bootstrap 95 % percentile interval of the median: whole sessions resampled with replacement."""
    groups: dict[date, list[float]] = {}
    for d, v in zip(days, values, strict=True):
        groups.setdefault(d, []).append(v)
    if not groups:
        return None
    arrays = [np.asarray(groups[d]) for d in sorted(groups)]
    rng = np.random.default_rng(seed)
    n = len(arrays)
    meds = np.empty(draws)
    for i in range(draws):
        idx = rng.integers(0, n, size=n)
        meds[i] = np.median(np.concatenate([arrays[j] for j in idx]))
    return float(np.percentile(meds, 2.5)), float(np.percentile(meds, 97.5))


def verdict(ci: tuple[float, float] | None, sessions: int, samples: int, band: float = BAND) -> str:
    if ci is None or sessions < MIN_SESSIONS or samples < MIN_SAMPLES:
        return "INSUFFICIENT"
    lo, hi = ci
    if -band <= lo and hi <= band:
        return "OK"
    if lo > band or hi < -band:
        return "MATERIAL"
    return "UNCLEAR"


def _r(x: float | None, k: int = 4) -> float | None:
    return None if x is None or not math.isfinite(x) else round(float(x), k)


def bucket_row(samples: Sequence[Sample], value: Callable[[Sample], float], *, draws: int = DRAWS,
               seed: int = SEED) -> dict[str, Any]:
    vals = [value(s) for s in samples]
    days = [s.day for s in samples]
    sessions = len(set(days))
    ci = boot_median(days, vals, draws=draws, seed=seed) if vals else None
    ks = [k for k in (implied_scale(s) for s in samples) if k is not None]
    return {"samples": len(vals), "sessions": sessions,
            "bias": _r(float(np.median(vals))) if vals else None,
            "ci95": [_r(ci[0]), _r(ci[1])] if ci else None,
            "verdict": verdict(ci, sessions, len(vals)),
            "rupee_error_per_lot": _r(float(np.median([(s.model - s.mid) * LOT for s in samples])), 1)
            if samples else None,
            "median_mid": _r(float(np.median([s.mid for s in samples])), 2) if samples else None,
            "iv_scale_k": _r(float(np.median(ks))) if ks else None}


def overall(rows: Mapping[str, Mapping[str, Any]]) -> str:
    keys = [f"{d}|{m}" for d in KEY_DTE for m in MONEYNESS]
    verdicts = [rows.get(k, {}).get("verdict", "INSUFFICIENT") for k in keys]
    if any(v == "MATERIAL" for v in verdicts):
        return "UNRELIABLE_0_1_DTE"
    if all(v == "OK" for v in verdicts):
        return "RELIABLE_0_1_DTE"
    return "UNDETERMINED"


def _corrected_error(k: float) -> Callable[[Sample], float]:
    def err(s: Sample) -> float:
        return math.log(s.priced(k) / s.mid)
    return err


def run(samples: Sequence[Sample], *, data: Mapping[str, Any] | None = None, draws: int = DRAWS,
        seed: int = SEED) -> dict[str, Any]:
    by: dict[str, list[Sample]] = {}
    for s in samples:
        if s.moneyness is not None:
            by.setdefault(f"{dte_bucket(s.dte)}|{s.moneyness}", []).append(s)
    buckets = {f"{d}|{m}": bucket_row(by.get(f"{d}|{m}", []), lambda s: s.log_error, draws=draws, seed=seed)
               for d in DTE_BUCKETS for m in MONEYNESS}
    # candidate correction: k per (moneyness, DTE 0 / 1 / 2+) from the FIT sessions, tested on the later ones
    fit_k: dict[str, float] = {}
    correction: dict[str, Any] = {}
    groups: dict[str, list[Sample]] = {}
    for s in samples:
        if s.moneyness is not None:
            groups.setdefault(f"{dte_group(s.dte)}|{s.moneyness}", []).append(s)
    for g in sorted(groups):
        fit = [k for k in (implied_scale(s) for s in groups[g] if s.day <= FIT_LAST_SESSION) if k is not None]
        test = [s for s in groups[g] if s.day > FIT_LAST_SESSION]
        if not fit:
            correction[g] = {"fit_samples": 0, "k": None, "test": None, "holds": "INSUFFICIENT"}
            continue
        k = float(np.median(fit))
        fit_k[g] = k
        good = [s for s in test if s.priced(k) > 0]
        row = bucket_row(good, _corrected_error(k), draws=draws, seed=seed)
        holds = {"OK": "HOLDS", "MATERIAL": "FAILS", "UNCLEAR": "UNCLEAR"}.get(row["verdict"], "INSUFFICIENT")
        correction[g] = {"fit_samples": len(fit), "fit_sessions": len({s.day for s in groups[g]
                                                                       if s.day <= FIT_LAST_SESSION}),
                         "k": _r(k), "test": row, "holds": holds}
    descriptive: dict[str, Any] = {"by_time_0_1_dte": {}, "skew_put_minus_call": {}, "pooled_by_dte": {}}
    for m in MONEYNESS:
        for label, (a, b) in (("morning", MORNING), ("afternoon", AFTERNOON)):
            sel = [s for s in samples if s.moneyness == m and s.dte <= 1 and a <= s.at <= b]
            descriptive["by_time_0_1_dte"][f"{label}|{m}"] = {
                "samples": len(sel), "sessions": len({s.day for s in sel}),
                "bias": _r(float(np.median([s.log_error for s in sel]))) if sel else None}
    for d in DTE_BUCKETS:
        for w in ("20_30", "10_20"):
            put, call = buckets[f"{d}|PUT_{w}"]["bias"], buckets[f"{d}|CALL_{w}"]["bias"]
            descriptive["skew_put_minus_call"][f"{d}|{w}"] = _r(put - call) if put is not None and call is not None \
                else None
        sel = [s for s in samples if dte_bucket(s.dte) == d]
        descriptive["pooled_by_dte"][d] = {"samples": len(sel), "sessions": len({s.day for s in sel}),
                                           "bias": _r(float(np.median([s.log_error for s in sel]))) if sel else None}
    return {"version": STUDY_VERSION, "data": dict(data or {}), "samples": len(samples),
            "sessions": sorted({s.day.isoformat() for s in samples}), "buckets": buckets,
            "overall": overall(buckets), "correction": correction, "descriptive": descriptive}


def render(rep: Mapping[str, Any]) -> list[str]:
    out = [f"Study T1 ({rep['version']}): research pricer vs recorded option mids",
           f"{rep['samples']:,} samples from {len(rep['sessions'])} sessions "
           f"({rep['sessions'][0] if rep['sessions'] else '-'} .. {rep['sessions'][-1] if rep['sessions'] else '-'})",
           f"OVERALL (0-1 DTE premium selling): {rep['overall']}", "",
           "bias = median log(model / mid); + = the model prices too HIGH; k = IV scale that reproduces the mid",
           f"{'DTE|bucket':<16}{'n':>6}{'sess':>5}{'bias':>9}  {'95 % interval':<19}{'Rs/lot':>9}{'k':>7}  verdict"]
    for key, b in rep["buckets"].items():
        ci = b["ci95"]
        ci_s = f"[{ci[0]:+.3f}, {ci[1]:+.3f}]" if ci else "-"
        bias = f"{b['bias']:+.3f}" if b["bias"] is not None else "-"
        rs = f"{b['rupee_error_per_lot']:+.0f}" if b["rupee_error_per_lot"] is not None else "-"
        k = f"{b['iv_scale_k']:.2f}" if b["iv_scale_k"] is not None else "-"
        out.append(f"{key:<16}{b['samples']:>6}{b['sessions']:>5}{bias:>9}  {ci_s:<19}{rs:>9}{k:>7}  {b['verdict']}")
    out += ["", "Candidate correction (k fitted on sessions to the fit cut-off, tested once after):"]
    for g, c in rep["correction"].items():
        t = c.get("test") or {}
        out.append(f"  {g:<14} k={c['k']}  test n={t.get('samples', 0)} sessions={t.get('sessions', 0)} "
                   f"bias={t.get('bias')} ci={t.get('ci95')} -> {c['holds']}")
    out += ["", "Pooled by DTE: " + ", ".join(f"{d}: {v['bias']} (n={v['samples']})"
                                              for d, v in rep["descriptive"]["pooled_by_dte"].items())]
    out += ["Skew (put minus call bias): " + ", ".join(f"{k}: {v}" for k, v in
                                                      rep["descriptive"]["skew_put_minus_call"].items()
                                                      if v is not None)]
    return out


__all__ = ["AFTERNOON", "LOT", "MORNING", "Sample", "atm_strike", "boot_median", "bucket_row", "dte_bucket",
           "dte_group", "implied_scale", "moneyness", "overall", "quote_ok", "render", "run", "verdict"]
