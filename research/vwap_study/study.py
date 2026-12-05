"""Study S1: VWAP + EMA on history, hypotheses H1-H6 (pure; design ``STUDY_S1``).

Inputs are prepared by the composition root (``research/__main__.py``):
index sessions (E1 ``Session``), the proxy signals on their 5-minute candles,
the E1 option ``Market`` / ``Fills`` and the bot's trade rules. Every option
result is an ESTIMATE (Black-Scholes, see ``research.orb_study.options``);
history signals come from the INDEX PROXY (time-weighted VWAP, no volume
filter), never from futures.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, time
from typing import Any

import numpy as np

from research.orb_study.data import LAST_BAR, Session, bar_close, bar_index
from research.orb_study.options import Fills, Market, OptTrade, Pricer, approx_long_atm
from research.orb_study.setups import Entry
from research.orb_study.stats import TEST_YEARS, apply_bonferroni, bootstrap_means, pass_rule, summary
from research.shadow.rules import TradeRules
from research.vwap_study.exits import BOT, H2_EXITS, H6_EXITS, ExitSpec, simulate
from research.vwap_study.registration import STUDY_VERSION
from research.vwap_study.signals import VwapSignal

SEED = 20261201
ESTIMATE = "ESTIMATE: Black-Scholes premiums, not real option prices"
PROXY = "INDEX PROXY: index price, time-weighted VWAP, no volume filter"
HORIZONS = (15, 30, 60)
BUCKETS = (("before_11", time(0, 0), time(11, 0)), ("11_to_13", time(11, 0), time(13, 0)),
           ("from_13", time(13, 0), time(23, 59)))


@dataclass(frozen=True)
class Gate:
    """The strategy's own risk limits (H1-GATED), per lot."""

    max_open: int = 2
    max_trades: int = 4
    cooldown_minutes: int = 15
    max_consecutive_losses: int = 3
    max_daily_loss: float = 5000.0


def entry_of(sig: VwapSignal, s: Session) -> Entry:
    """Entry at the signal candle's end: its last 1-minute bar, spot = the candle close."""
    m = bar_index(sig.candle_end) - 1
    return Entry("VWAP_EMA", 0, sig.day, m, sig.direction, float(sig.close), math.nan, math.nan, math.nan)


def _minute(m: int) -> int:
    t = bar_close(m)
    return t.hour * 60 + t.minute


def direction_moves(s: Session, e: Entry) -> dict[int, float]:
    """Signed index move (points) from the entry close to ``h`` minutes later (capped at 15:29; a missing bar
    -> the latest earlier one)."""
    out = {}
    for h in HORIZONS:
        m1 = min(e.m + h, LAST_BAR)
        while m1 > e.m and not s.present(m1):
            m1 -= 1
        out[h] = e.direction * (float(s.c[m1]) - e.spot) if m1 > e.m else 0.0
    return out


def _r_stats(trades: Sequence[OptTrade]) -> dict[str, Any]:
    rs = [t.net / t.info["r_rupees"] for t in trades if t.info.get("r_rupees")]
    wins = [x for x in rs if x > 0]
    losses = [x for x in rs if x < 0]
    w = [t.net for t in trades if t.net > 0]
    lo = [t.net for t in trades if t.net < 0]
    ratio = (np.mean(w) / -np.mean(lo)) if w and lo else None
    return {"avg_win_r": round(float(np.mean(wins)), 3) if wins else None,
            "avg_loss_r": round(float(np.mean(losses)), 3) if losses else None,
            "win_loss_ratio": round(float(ratio), 3) if ratio is not None else None}


def trade_summary(trades: Sequence[OptTrade]) -> dict[str, Any]:
    out = summary([t.day for t in trades], [t.net for t in trades])
    out.update(_r_stats(trades))
    out["costs_total"] = round(sum(t.costs for t in trades), 2)
    out["exit_reasons"] = {r: sum(1 for t in trades if t.exit_reason == r)
                           for r in sorted({t.exit_reason for t in trades})}
    pf, wl = out.get("profit_factor"), out.get("win_loss_ratio")
    out["targets"] = {"win_loss_ratio_ge_1_5": wl is not None and wl >= 1.5,
                      "profit_factor_ge_1_3": pf is not None and pf >= 1.3}
    out["label"] = ESTIMATE
    return out


def _test(days: Sequence[date], values: Sequence[float]) -> dict[str, Any]:
    return pass_rule(days, values, seed=SEED)


def _paired(a: dict[Any, OptTrade], b: dict[Any, OptTrade]) -> tuple[list[date], list[float]]:
    keys = sorted(set(a) & set(b), key=str)
    return [a[k].day for k in keys], [a[k].net - b[k].net for k in keys]


def gated(rows: Sequence[tuple[Entry, OptTrade]], g: Gate) -> list[tuple[Entry, OptTrade]]:
    """H1-GATED: the strategy's risk limits in time order per day."""
    out: list[tuple[Entry, OptTrade]] = []
    by_day: dict[date, list[tuple[Entry, OptTrade]]] = {}
    for e, t in rows:
        by_day.setdefault(e.day, []).append((e, t))
    for day in sorted(by_day):
        kept: list[tuple[Entry, OptTrade]] = []
        for e, t in sorted(by_day[day], key=lambda x: (x[0].m, -x[0].direction)):
            now = _minute(e.m)
            closed = sorted((x for x in kept if _minute(x[1].exit_m) <= now), key=lambda x: _minute(x[1].exit_m))
            open_now = len(kept) - len(closed)
            streak = 0
            for _, ct in closed:
                streak = streak + 1 if ct.net < 0 else 0
            last_loss = max((_minute(ct.exit_m) for _, ct in closed if ct.net < 0), default=None)
            realised = sum(ct.net for _, ct in closed)
            if (open_now >= g.max_open or len(kept) >= g.max_trades or streak >= g.max_consecutive_losses
                    or realised <= -g.max_daily_loss
                    or (last_loss is not None and now - last_loss < g.cooldown_minutes)):
                continue
            kept.append((e, t))
        out += kept
    return out


def loss_stop(rows: Sequence[tuple[Entry, OptTrade]], k: int) -> list[tuple[Entry, OptTrade]]:
    """H4: no new entry once ``k`` losing trades of the day have closed (open trades are kept)."""
    out: list[tuple[Entry, OptTrade]] = []
    by_day: dict[date, list[tuple[Entry, OptTrade]]] = {}
    for e, t in rows:
        by_day.setdefault(e.day, []).append((e, t))
    for day in sorted(by_day):
        kept: list[tuple[Entry, OptTrade]] = []
        for e, t in sorted(by_day[day], key=lambda x: (x[0].m, -x[0].direction)):
            now = _minute(e.m)
            losses = sum(1 for _, ct in kept if ct.net < 0 and _minute(ct.exit_m) <= now)
            if losses < k:
                kept.append((e, t))
        out += kept
    return out


def _day_sums(rows: Sequence[tuple[Entry, OptTrade]]) -> dict[date, float]:
    acc: dict[date, float] = {}
    for e, t in rows:
        acc[e.day] = acc.get(e.day, 0.0) + t.net
    return acc


def difference_test(a_days: Sequence[date], a: Sequence[float], b_days: Sequence[date],
                    b: Sequence[float]) -> dict[str, Any]:
    """H5: mean(a) - mean(b) with the three conditions (day-block bootstrap of each group, same seed)."""
    if not a or not b:
        return {"n": 0, "passed": False, "reason": "empty group"}
    ba = bootstrap_means(a_days, a, seed=SEED)
    bb = bootstrap_means(b_days, b, seed=SEED + 1)
    boot = ba - bb
    years = {}
    for y in TEST_YEARS:
        xa = [x for d, x in zip(a_days, a, strict=True) if d.year == y]
        xb = [x for d, x in zip(b_days, b, strict=True) if d.year == y]
        years[str(y)] = round(float(np.mean(xa) - np.mean(xb)), 3) if xa and xb else None
    mean = float(np.mean(a) - np.mean(b))
    lo, hi = float(np.percentile(boot, 2.5)), float(np.percentile(boot, 97.5))
    good = sum(1 for v in years.values() if v is not None and v > 0)
    c1, c2, c3 = mean > 0, good >= 3, lo > 0
    return {"n": len(a) + len(b), "mean": round(mean, 3), "ci95": [round(lo, 3), round(hi, 3)],
            "year_means": years, "positive_years": good, "after_costs_positive": c1, "years_ok": c2,
            "ci_excludes_zero": c3, "passed": bool(c1 and c2 and c3), "_boot": boot}


def run(sessions: Sequence[Session], signals: Sequence[VwapSignal], *, mk: Market, fills: Fills,
        rules: TradeRules, gate: Gate, is_expiry: Callable[[date], bool], data: dict[str, Any] | None = None,
        progress: Callable[[str], None] | None = None) -> dict[str, Any]:
    by_day = {s.day: s for s in sessions}
    tests: dict[str, dict[str, Any]] = {}
    rep: dict[str, Any] = {"study": STUDY_VERSION, "signals_source": PROXY, "label": ESTIMATE, "data": data or {}}
    entries: list[tuple[Entry, Session]] = [(entry_of(g, by_day[g.day]), by_day[g.day]) for g in signals
                                            if g.day in by_day]
    rep["signals"] = {"total": len(entries), "ce": sum(1 for e, _ in entries if e.direction > 0),
                      "pe": sum(1 for e, _ in entries if e.direction < 0),
                      "sessions": len(sessions), "sessions_with_signal": len({e.day for e, _ in entries})}
    # H1(a) direction
    moves = {h: [(e.day, direction_moves(s, e)[h]) for e, s in entries] for h in HORIZONS}
    rep["H1_direction"] = {}
    for h, mv in moves.items():
        v = [x for _, x in mv]
        rep["H1_direction"][f"{h}m"] = {"n": len(v), "hit_rate": round(100 * float(np.mean([x > 0 for x in v])), 1)
                                        if v else None, "mean_points": round(float(np.mean(v)), 3) if v else None}
        tests[f"H1a_{h}m"] = _test([d for d, _ in mv], v)
    # trades for every exit variant
    pricers: dict[tuple[date, int], Pricer] = {}
    refused: dict[str, int] = {}
    results: dict[str, dict[tuple[date, int, int], tuple[Entry, OptTrade]]] = {}
    specs: list[ExitSpec] = [BOT, *H2_EXITS, *H6_EXITS]
    for i, (e, s) in enumerate(entries):
        if progress and i and i % 500 == 0:
            progress(f"s1: {i} / {len(entries)} entries")
        key = (e.day, e.m)
        p = pricers.get(key) or Pricer(s, e.m, mk)
        pricers[key] = p
        if not p.ok:
            refused["NO_PRICER"] = refused.get("NO_PRICER", 0) + 1
            continue
        for spec in specs:
            t = simulate(s, e, p, fills, rules, spec)
            if isinstance(t, str):
                if spec is BOT:
                    refused[t] = refused.get(t, 0) + 1
                continue
            results.setdefault(spec.name, {})[(e.day, e.m, e.direction)] = (e, t)
    rep["refused"] = refused
    bot = results.get("BOT", {})
    bot_rows = list(bot.values())
    rep["H1_trade"] = trade_summary([t for _, t in bot_rows])
    tests["H1b_bot"] = _test([t.day for _, t in bot_rows], [t.net for _, t in bot_rows])
    g_rows = gated(bot_rows, gate)
    rep["H1_gated"] = trade_summary([t for _, t in g_rows])
    tests["H1c_gated"] = _test([t.day for _, t in g_rows], [t.net for _, t in g_rows])
    # H2 / H6 exits, each alone and paired vs H1
    for group, exits in (("H2", H2_EXITS), ("H6", H6_EXITS)):
        rep[group] = {}
        for spec in exits:
            rows = results.get(spec.name, {})
            ts = [t for _, t in rows.values()]
            days, diff = _paired({k: t for k, (_, t) in rows.items()}, {k: t for k, (_, t) in bot.items()})
            rep[group][spec.name] = {"result": trade_summary(ts), "paired_vs_H1": summary(days, diff)}
            tests[f"{group}_{spec.name}"] = _test([t.day for t in ts], [t.net for t in ts])
            tests[f"{group}_{spec.name}_minus_H1"] = _test(days, diff)
    hold = results.get("HOLD", {})
    approx = [approx_long_atm(e, e.direction * (float(by_day[e.day].c[t.exit_m]) - e.spot), pricers[(e.day, e.m)],
                              fills)["net"] for e, t in hold.values()]
    rep["H2_hold_approximation_check"] = {"black_scholes_total": round(sum(t.net for _, t in hold.values()), 2),
                                          "half_points_x_lot_total": round(float(sum(approx)), 2),
                                          "n": len(approx)}
    # H3 time of day
    rep["H3"] = {}
    for name, lo, hi in BUCKETS:
        bucket = [t for e, t in bot_rows if lo <= bar_close(e.m) < hi]
        rep["H3"][name] = trade_summary(bucket)
        tests[f"H3_{name}"] = _test([t.day for t in bucket], [t.net for t in bucket])
    # H4 daily loss count
    rep["H4"] = {}
    base_days = _day_sums(bot_rows)
    for k in (1, 2):
        kept = loss_stop(bot_rows, k)
        kd = _day_sums(kept)
        days = sorted(base_days)
        diff = [kd.get(d, 0.0) - base_days[d] for d in days]
        removed = [t for (e, t) in bot_rows if (e.day, e.m, e.direction) not in
                   {(x.day, x.m, x.direction) for x, _ in kept}]
        rep["H4"][f"STOP{k}"] = {"result": trade_summary([t for _, t in kept]), "paired_days": summary(days, diff),
                                 "days_cut": sum(1 for x in diff if abs(x) > 1e-9),
                                 "removed_trades": len(removed), "removed_total": round(sum(t.net for t in removed), 2),
                                 "good_days_cut": sum(1 for x in diff if x < -1e-9)}
        tests[f"H4_STOP{k}_minus_none"] = _test(days, diff)
    # H5 expiry day
    exp = [(e, t) for e, t in bot_rows if is_expiry(e.day)]
    other = [(e, t) for e, t in bot_rows if not is_expiry(e.day)]
    exp_signals = sum(1 for e, _ in entries if is_expiry(e.day))
    rep["H5"] = {"expiry_day": trade_summary([t for _, t in exp]), "other_days": trade_summary([t for _, t in other]),
                 "expiry_day_signals": exp_signals, "expiry_day_refused": exp_signals - len(exp),
                 "note": "a signal is refused when the estimated ATM premium is outside the bot's premium band "
                         "(40-400); on expiry days the estimated premium is often below 40"}
    tests["H5_expiry"] = _test([t.day for _, t in exp], [t.net for _, t in exp])
    tests["H5_other"] = _test([t.day for _, t in other], [t.net for _, t in other])
    tests["H5_expiry_minus_other"] = difference_test([t.day for _, t in exp], [t.net for _, t in exp],
                                                     [t.day for _, t in other], [t.net for _, t in other])
    rep["tests_run"] = apply_bonferroni(tests)
    rep["tests"] = tests
    return rep


def render_text(rep: dict[str, Any]) -> list[str]:
    out = [f"STUDY S1 VWAP+EMA ({rep['study']}) - signals: {rep['signals_source']}; trades: {rep['label']}",
           f"signals {rep['signals']}  refused {rep['refused']}"]
    for h, d in rep["H1_direction"].items():
        out.append(f"H1a {h}: {d}")

    def line(name: str, s: dict[str, Any]) -> str:
        return (f"{name:<14} n={s.get('trades', 0):>5} mean={s.get('mean')} total={s.get('total')} "
                f"win%={s.get('win_rate')} PF={s.get('profit_factor')} W/L={s.get('win_loss_ratio')} "
                f"avgW_R={s.get('avg_win_r')} avgL_R={s.get('avg_loss_r')} maxDD={s.get('max_drawdown')}")

    out.append(line("H1 bot", rep["H1_trade"]))
    out.append(line("H1 gated", rep["H1_gated"]))
    for group in ("H2", "H6"):
        for name, v in rep[group].items():
            out.append(line(f"{group} {name}", v["result"]) + f"  diff_mean={v['paired_vs_H1'].get('mean')}")
    out.append(f"H2 approx check {rep['H2_hold_approximation_check']}")
    for name, v in rep["H3"].items():
        out.append(line(f"H3 {name}", v))
    for name, v in rep["H4"].items():
        out.append(line(f"H4 {name}", v["result"]) + f"  days_cut={v['days_cut']} removed={v['removed_total']}")
    out.append(line("H5 expiry", rep["H5"]["expiry_day"]))
    out.append(line("H5 other", rep["H5"]["other_days"]))
    out.append(f"pass-rule tests run: {rep['tests_run']}")
    for k, t in rep["tests"].items():
        out.append(f"  {k:<24} {t.get('verdict')} mean={t.get('mean')} ci95={t.get('ci95')} "
                   f"years+={t.get('positive_years')}")
    return out


__all__ = ["ESTIMATE", "PROXY", "SEED", "Gate", "difference_test", "direction_moves", "entry_of", "gated",
           "loss_stop", "render_text", "run", "trade_summary"]
