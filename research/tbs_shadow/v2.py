"""TBS shadow tbs.v2: S1 / S2 variants judged per 1 lot, in rupees and R (pure; design ``registration_v2``).

Uses the tbs.v1 simulator (``simulate.run_trade``) at exactly 1 lot with the v2 switches. Nothing here can place
an order: research imports only, a dictionary out.
"""

from __future__ import annotations

import statistics
from collections.abc import Sequence
from typing import Any

import numpy as np

from research.orb_study.options import Fills
from research.tbs_shadow.registration import S1_ENTRY, S2_ENTRY, S2_WING_STRIKES, STRIKE_STEP
from research.tbs_shadow.registration_v2 import (
    CONFIDENCE,
    DRAWS,
    EVAL_FIRST_SESSION,
    LOTS,
    MIN_SESSIONS,
    SEED,
    STUDY_VERSION,
    VARIANTS,
)
from research.tbs_shadow.registration_v4 import S1C_WING_DELTA
from research.tbs_shadow.simulate import Chain, Side, run_trade, s1_delta_wing_sides, s1_sides, s2_short


def variant_sides(ch: Chain, strategy: str, which: str, ms: int, spot: float) -> tuple[list[Side] | None, str]:
    if strategy == "S1":
        if which == "WING_DELTA":  # tbs.v4 S1c: wings at the recorded 0.15-delta strikes
            return s1_delta_wing_sides(ch, ms, spot, S1C_WING_DELTA)
        if which != "BOTH":
            raise ValueError(f"unknown S1 wing rule {which!r}")
        return s1_sides(ch, ms, spot)
    w = S2_WING_STRIKES * STRIKE_STEP
    sides: list[Side] = []
    for call in ((True, False) if which == "BOTH" else ((which == "CALL"),)):
        k = s2_short(ch, ms, spot, call)
        if k is None:
            return None, f"no recorded {'call' if call else 'put'} with |delta| in range"
        sides.append(Side(call, k, k + w if call else k - w))
    return sides, ""


Variants = dict[str, tuple[str, str, float | None, str]]


def run_session(ch: Chain, f: Fills, variants: Variants = VARIANTS) -> dict[str, dict[str, Any]]:
    """One session: one 1-lot trade per variant (``variants``: tbs.v2's, or tbs.v3's with S1b's price stop)."""
    out: dict[str, dict[str, Any]] = {}
    for name, (strategy, which, stop, pstop) in variants.items():
        entry = S1_ENTRY if strategy == "S1" else S2_ENTRY
        ms0 = ch.to_ms(ch.day, entry)
        spot = ch.spot(ms0)
        row: dict[str, Any] = {"day": ch.day.isoformat(), "dte": ch.dte, "spot": spot,
                               "judged": ch.day >= EVAL_FIRST_SESSION}
        if spot is None:
            out[name] = {**row, "outcome": "NO_DATA", "why": "no fresh NIFTY quote"}
            continue
        sides, why = variant_sides(ch, strategy, which, ms0, spot)
        if sides is None:
            out[name] = {**row, "outcome": "NO_DATA", "why": why}
            continue
        t = run_trade(ch, sides, entry, stop if stop is not None else 0.0, f, lots=LOTS,
                      side_stops=stop is not None, position_stop=pstop)
        if t["outcome"] != "TRADED":
            out[name] = {**row, **t}
            continue
        r = t["risk_per_lot"] if pstop == "RISK" else t["max_loss_per_lot"]
        out[name] = {**row, "outcome": "TRADED", "net": t["net"], "r": round(r, 2),
                     "net_r": round(t["net"] / r, 4) if r > 0 else None, "exit": t["exit"], "charges": t["charges"],
                     "credit_per_unit": t["credit_per_unit"], "strikes": t["strikes"], "sides": t["sides"],
                     "stale": t["stale"]}
    return out


def boot_interval(xs: Sequence[float], *, seed: int = SEED, draws: int = DRAWS,
                  confidence: float = CONFIDENCE) -> tuple[float, float]:
    """Percentile interval of the mean, resampling sessions (one trade each) with replacement."""
    rng = np.random.default_rng(seed)
    arr = np.asarray(xs, dtype=float)
    means = sorted(float(m) for m in arr[rng.integers(0, len(arr), size=(draws, len(arr)))].mean(axis=1))
    lo_i = int((1 - confidence) / 2 * draws)
    hi_i = min(draws - 1, int((1 + confidence) / 2 * draws) - 1)
    return round(means[lo_i], 4), round(means[hi_i], 4)


def verdict(xs: Sequence[float], confidence: float = CONFIDENCE) -> tuple[str, tuple[float, float] | None]:
    if len(xs) < MIN_SESSIONS:
        return "INSUFFICIENT", (boot_interval(xs, confidence=confidence) if len(xs) >= 2 else None)
    lo, hi = boot_interval(xs, confidence=confidence)
    return ("PASS" if lo > 0 else "FAIL" if hi < 0 else "UNCLEAR"), (lo, hi)


def _stats(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    if not rows:
        return {"n": 0}
    net = [r["net"] for r in rows]
    rs = [r["net_r"] for r in rows if r["net_r"] is not None]
    exits: dict[str, int] = {}
    for r in rows:
        exits[r["exit"]] = exits.get(r["exit"], 0) + 1
    return {"n": len(rows), "total": round(sum(net), 2), "mean": round(statistics.fmean(net), 2),
            "median": round(statistics.median(net), 2), "mean_r": round(statistics.fmean(rs), 4) if rs else None,
            "win_share": round(sum(x > 0 for x in net) / len(net), 3), "exits": exits,
            "mean_charges": round(statistics.fmean(r["charges"] for r in rows), 2),
            "median_r_rupees": round(statistics.median(r["r"] for r in rows), 2)}


def summarise(rows: Sequence[dict[str, Any]], confidence: float = CONFIDENCE) -> dict[str, Any]:
    traded = [r for r in rows if r["outcome"] == "TRADED"]
    judged = [r for r in traded if r["judged"]]
    seen = [r for r in traded if not r["judged"]]
    v, interval = verdict([r["net_r"] for r in judged if r["net_r"] is not None], confidence)
    by_dte = {str(d): _stats([r for r in traded if r["dte"] == d]) for d in sorted({r["dte"] for r in traded})}
    no_data: dict[str, int] = {}
    for r in rows:
        if r["outcome"] != "TRADED":
            no_data[r.get("why", "")] = no_data.get(r.get("why", ""), 0) + 1
    return {"sessions": len(rows), "no_data": no_data, "seen": _stats(seen), "judged": _stats(judged),
            "verdict": v, "interval_mean_r": interval, "all_by_dte": by_dte}


def run(chains: Sequence[Chain], f: Fills, *, data: dict[str, Any] | None = None, variants: Variants = VARIANTS,
        version: str = STUDY_VERSION, confidence: float = CONFIDENCE) -> dict[str, Any]:
    """tbs.v2 by default; tbs.v3 = ``run(..., variants=registration_v3.VARIANTS, version="tbs.v3")`` (the
    judgement, its first session and everything else are the same); tbs.v4 adds S1c and its Bonferroni
    ``confidence`` counts six variants."""
    per: dict[str, list[dict[str, Any]]] = {name: [] for name in variants}
    for ch in sorted(chains, key=lambda c: c.day):
        for name, row in run_session(ch, f, variants).items():
            per[name].append(row)
    return {"study": version, "shadow_only": True, "lots": LOTS, "lot": f.lot,
            "judged_from": EVAL_FIRST_SESSION.isoformat(), "confidence": confidence, "data": data or {},
            "summary": {name: summarise(rows, confidence) for name, rows in per.items()}, "sessions": per}


def render(rep: dict[str, Any]) -> list[str]:
    out = [f"TBS shadow ({rep['study']}): 1 lot per trade, rupees and R; judged only from {rep['judged_from']} "
           f"(earlier sessions SEEN); SHADOW ONLY (no order)", ""]
    conf = f"{100 * rep.get('confidence', CONFIDENCE):.4g}%"
    for name, s in rep["summary"].items():
        j, sn = s["judged"], s["seen"]
        iv = s["interval_mean_r"]
        out.append(f"{name}: {s['verdict']} (judged n {j['n']} of {MIN_SESSIONS} needed"
                   + (f", mean R {j['mean_r']}, {conf} interval {iv}" if j["n"] else "") + ")")
        for label, st in (("judged", j), ("SEEN", sn)):
            if st["n"]:
                out.append(f"  {label}: n {st['n']}, total Rs {st['total']:,.0f}, mean Rs {st['mean']:,.0f}, "
                           f"median Rs {st['median']:,.0f}, mean R {st['mean_r']}, win share {st['win_share']:.0%}, "
                           f"median R = Rs {st['median_r_rupees']:,.0f}, exits {st['exits']}")
        if s["no_data"]:
            out.append("  not traded: " + "; ".join(f"{k} x{v}" for k, v in s["no_data"].items()))
        out.append("")
    out.append("Per session (variant day dte: outcome | net Rs | R Rs | net R | exit):")
    for name, rows in rep["sessions"].items():
        for r in rows:
            tag = "" if r["judged"] else " (SEEN)"
            if r["outcome"] == "TRADED":
                out.append(f"  {name} {r['day']}{tag} dte {r['dte']}: TRADED | {r['net']} | {r['r']} | "
                           f"{r['net_r']} | {r['exit']}")
            else:
                out.append(f"  {name} {r['day']}{tag} dte {r['dte']}: {r['outcome']} | {r.get('why', '')}")
    return out


__all__ = ["boot_interval", "render", "run", "run_session", "summarise", "variant_sides", "verdict"]
