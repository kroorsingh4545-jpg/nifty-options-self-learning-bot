"""S10 report: measures per rule, the pre-registered verdicts, and the plain-English Markdown (pure)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from research.s10 import registration as reg
from research.s10.engine import RunResult, Trade, identical
from research.s10.exits import BREAKEVEN_STOP
from research.s10.stats import summarize, verdict

DESCRIPTIONS = {
    reg.BASE: "Current rules",
    reg.R1: "R1 break-even stop at +8 %",
    reg.R2: "R2 bot-wide: max 2 entries a day, stop after 2 losses in a row",
    reg.R2_CROSS_DAY: "R2 cross-day (loss count carries over days)",
    reg.R3: "R3 half risk after a winning first trade",
    reg.R3_EXACT_HALF: "R3 exact half quantity",
    reg.R5A: "R5a no entries on expiry day (no 0DTE)",
    reg.R5B: "R5b next week's expiry on expiry day",
}


def _summ(trades: Sequence[Trade]) -> dict[str, Any]:
    return summarize(trades, draws=reg.BOOTSTRAP_DRAWS, seed=reg.BOOTSTRAP_SEED, level=reg.CI_LEVEL)


def part_report(runs: Mapping[str, RunResult], *, by_year: bool = False) -> dict[str, Any]:
    """Every rule's measures on one part, next to the current rules."""
    base = runs[reg.BASE]
    out: dict[str, Any] = {}
    base_keys = {t.key: t for t in base.trades}
    for name, rr in runs.items():
        s = _summ(rr.trades)
        s["same_trades_as_current"] = identical(rr.trades, base.trades)
        s["removed_share"] = round(1 - len(rr.trades) / len(base.trades), 4) if base.trades else None
        s["refused"] = dict(sorted(rr.refused.items()))
        s["counts"] = rr.counts
        s["exit_reasons"] = dict(Counter(t.reason for t in rr.trades).most_common())
        s["by_strategy"] = {sid: {k: v for k, v in _summ([t for t in rr.trades if t.strategy == sid]).items()
                                  if k in ("trades", "win_rate", "mean_r", "total_net", "max_drawdown")}
                            for sid in sorted({t.strategy for t in rr.trades})}
        if name == reg.R1:
            be = [t for t in rr.trades if t.reason == BREAKEVEN_STOP]
            s["breakeven_exits"] = len(be)
            s["breakeven_armed"] = sum(1 for t in rr.trades if "breakeven_armed" in t.flags)
            s["breakeven_exits_current_rules_exit"] = dict(Counter(
                base_keys[t.key].reason if t.key in base_keys else "NOT_A_CURRENT_TRADE" for t in be).most_common())
        if by_year:
            years = sorted({t.day.year for t in base.trades} | {t.day.year for t in rr.trades})
            s["by_year"] = {str(y): {k: v for k, v in _summ([t for t in rr.trades if t.day.year == y]).items()
                                     if k in ("trades", "win_rate", "mean_r", "total_net", "max_drawdown")}
                            for y in years}
        out[name] = s
    return out


def verdicts(history: Mapping[str, Any], shadow: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for part, names, label in ((history, reg.JUDGED_ON_HISTORY, "history 2022-2025"),
                               (shadow, reg.JUDGED_ON_SHADOW, "shadow outcomes")):
        for name in names:
            r = part[name]
            out[name] = {"part": label, **verdict(r, part[reg.BASE], same_trades=r["same_trades_as_current"],
                                                  dd_share_max=reg.DD_SHARE_MAX)}
    out["R4"] = {"part": None, "verdict": "SKIPPED", "why": reg.R4_SKIPPED}
    return out


def build(*, history: Mapping[str, RunResult], after_s9: Mapping[str, RunResult], shadow: Mapping[str, RunResult],
          data: Mapping[str, Any]) -> dict[str, Any]:
    h = part_report(history, by_year=True)
    sh = part_report(shadow)
    return {
        "version": reg.VERSION, "preregistration": {"file": reg.PREREG_FILE, "commit": reg.PREREG_COMMIT,
                                                    "first_draft": reg.FIRST_DRAFT_COMMIT},
        "data": dict(data),
        "verdicts": verdicts(h, sh),
        "history_2022_2025": h,
        "after_s9_2026_12_18_on": part_report(after_s9) if after_s9 and after_s9[reg.BASE].trades else {},
        "shadow_outcomes": sh,
    }


# --------------------------------------------------------------------------- #
# Markdown
# --------------------------------------------------------------------------- #
def _rs(x: float | None) -> str:
    if x is None:
        return "-"
    return f"Rs {x:,.0f}" if x >= 0 else f"Rs -{abs(x):,.0f}"


def _pct(x: float | None) -> str:
    return "-" if x is None else f"{100 * x:.1f} %"


def _r(x: float | None) -> str:
    return "-" if x is None else f"{x:+.3f}"


def _ci(s: Mapping[str, Any]) -> str:
    return f"{_r(s['mean_r'])} ({_r(s['ci_low'])} to {_r(s['ci_high'])})"


def _vs(s: Mapping[str, Any], b: Mapping[str, Any]) -> str:
    if s is b:
        return "-"
    dd = "-" if not b["max_drawdown"] else f"{100 * (s['max_drawdown'] / b['max_drawdown'] - 1):+.0f} % DD"
    mr = "-" if s["mean_r"] is None or b["mean_r"] is None else f"{s['mean_r'] - b['mean_r']:+.3f} R"
    return f"{mr}, {_rs(s['total_net'] - b['total_net'])} total, {dd}"


def _table(part: Mapping[str, Any], names: Sequence[str], judged: Mapping[str, Any] | None) -> list[str]:
    lines = ["| Rule | Trades | Win rate | Mean R (99 % CI) | Total after charges | Max drawdown | vs current rules |"
             " Verdict |", "|---|---|---|---|---|---|---|---|"]
    b = part[reg.BASE]
    for n in names:
        if n not in part:
            continue
        s = part[n]
        v = "baseline" if n == reg.BASE else (judged[n]["verdict"] if judged and n in judged else "info only")
        lines.append(f"| {DESCRIPTIONS[n]} | {s['trades']:,} | {_pct(s['win_rate'])} | {_ci(s)} | {_rs(s['total_net'])}"
                     f" | {_rs(s['max_drawdown'])} | {_vs(s, b) if n != reg.BASE else '-'} | **{v}** |")
    return lines


def render_markdown(rep: Mapping[str, Any]) -> str:
    v = rep["verdicts"]
    h, sh, d = rep["history_2022_2025"], rep["shadow_outcomes"], rep["data"]
    passed = [n for n, x in v.items() if x["verdict"] == "PASS"]
    out = ["# S10: five rule changes vs the current rules: report", ""]
    out.append(f"**{'No rule passed.' if not passed else 'Passed: ' + ', '.join(passed) + '.'}** "
               "Each rule was tested alone against the current rules, with the pass rule fixed in advance (99 % CI "
               "of mean R above 0, or drawdown down 30 % or more with mean R not worse).")
    out.append("")
    out.append(f"Pre-registration: `{rep['preregistration']['file']}`, commit `{rep['preregistration']['commit']}` "
               f"(first draft `{rep['preregistration']['first_draft']}`), before any S10 result.")
    out += ["", "## Verdicts", "", "| Rule | Judged on | (a) CI low > 0 | (b) DD -30 %, mean R not worse | Verdict |",
            "|---|---|---|---|---|"]
    for n, x in v.items():
        if x["verdict"] == "SKIPPED":
            out.append("| R4 NIFTY + BANKNIFTY same direction | - | - | - | **SKIPPED** (no BANKNIFTY data) |")
            continue
        out.append(f"| {DESCRIPTIONS[n]} | {x['part']} | {'yes' if x['a'] else 'no'} | {'yes' if x['b'] else 'no'} |"
                   f" **{x['verdict']}** |")
    out += ["", "## History 2022-2025 (ORB only, ESTIMATED option prices, lot 65, bot sizer Rs 3,000)", ""]
    out += _table(h, [reg.BASE, reg.R1, reg.R2, reg.R3, reg.R3_EXACT_HALF, reg.R5A, reg.R5B], v)
    out += ["", "R2 on history is information only (ORB alone already has at most 2 entries a day); "
            "R3 exact half is information only.", ""]
    out += ["## Shadow outcomes (ORB + VWAP + EMA as one bot, real recorded quotes)", ""]
    out += [f"{d.get('shadow', {}).get('candidates', '?')} FILLED shadow trades as candidates, "
            f"{d.get('shadow', {}).get('first_day', '?')} .. {d.get('shadow', {}).get('last_day', '?')}, "
            f"{d.get('shadow', {}).get('sessions', '?')} sessions. Only R2 is judged here; the rest is a real-quote "
            "check. Most of these dates fall inside S9's TEST period (the data is different: recorded option "
            "quotes, not S9's 1-minute index history).", ""]
    out += _table(sh, [reg.BASE, reg.R2, reg.R2_CROSS_DAY, reg.R1, reg.R3, reg.R3_EXACT_HALF, reg.R5A, reg.R5B], v)
    out += ["", "By strategy (shadow):", "", "| Rule | Strategy | Trades | Win rate | Mean R | Total | Max DD |",
            "|---|---|---|---|---|---|---|"]
    for n in (reg.BASE, reg.R2, reg.R2_CROSS_DAY):
        for sid, x in sh[n]["by_strategy"].items():
            out.append(f"| {DESCRIPTIONS[n]} | {sid} | {x['trades']} | {_pct(x['win_rate'])} | {_r(x['mean_r'])} |"
                       f" {_rs(x['total_net'])} | {_rs(x['max_drawdown'])} |")
    out += ["", "## Details", ""]
    r1 = h[reg.R1]
    out.append(f"* R1 (history): break-even stop armed on {r1['breakeven_armed']:,} trades; it closed "
               f"{r1['breakeven_exits']:,} of them. Under the current rules those trades had ended: "
               f"{', '.join(f'{k} {c}' for k, c in r1['breakeven_exits_current_rules_exit'].items()) or 'none'}.")
    r3 = h[reg.R3]
    out.append(f"* R3 (history): {r3['counts']['halved']:,} second trades halved; refused for size 0 at the half "
               f"budget: {r3['refused'].get('SIZE_ZERO_HALF_BUDGET', 0):,}.")
    for n in (reg.R5A, reg.R5B):
        out.append(f"* {n} (history): {h[n]['trades']:,} trades ({_pct(h[n]['removed_share'])} fewer than the current "
                   f"rules); mean net per kept trade {_rs(h[n]['mean_net'])} vs {_rs(h[reg.BASE]['mean_net'])}.")
    r2 = sh[reg.R2]
    out.append(f"* R2 (shadow): {r2['counts']['r2_cap_refused']} entries refused by the 2-a-day cap and "
               f"{r2['counts']['r2_stop_refused']} by the 2-losses stop; trades removed "
               f"{_pct(r2['removed_share'])}.")
    out.append(f"* R5b (shadow): {d.get('shadow', {}).get('r5b', {})}")
    out += ["", "Refusals by rule (history):", ""]
    for n, s in h.items():
        out.append(f"* {n}: {s['refused']}")
    out += ["", "Refusals by rule (shadow):", ""]
    for n, s in sh.items():
        out.append(f"* {n}: {s['refused']}")
    out += ["", "Exit reasons (history):", ""]
    for n, s in h.items():
        out.append(f"* {n}: {s['exit_reasons']}")
    out += ["", "### By year (history)", "", "| Rule | Year | Trades | Win rate | Mean R | Total | Max DD |",
            "|---|---|---|---|---|---|---|"]
    for n, s in h.items():
        for y, x in s["by_year"].items():
            out.append(f"| {n} | {y} | {x['trades']} | {_pct(x['win_rate'])} | {_r(x['mean_r'])} |"
                       f" {_rs(x['total_net'])} | {_rs(x['max_drawdown'])} |")
    a = rep.get("after_s9_2026_12_18_on") or {}
    if a:
        out += ["", "### After S9: 2026-12-18 onward (information only, few sessions)", ""]
        out += _table(a, [reg.BASE, reg.R1, reg.R3, reg.R5A, reg.R5B], None)
    out += ["", "## Data", ""]
    for k, x in d.items():
        out.append(f"* {k}: {x}")
    out += ["", "## Limits", "",
            "ESTIMATED option prices on history (flat VIX IV, no skew, no liquidity filter); 1-minute bars (stop "
            "checked first); one lot size for every year; the loss limits use realized P&L plus the open trades' "
            "initial stop risk (no mark-to-market); the shadow part is small (about 30 sessions) and its R1 / R5b "
            "re-simulation ignores bid depth. A PASS only allows a forward shadow log with the owner's approval; "
            "nothing goes into the PAPER bot without the owner's approval and `/audit-risk`.", ""]
    return "\n".join(out)


__all__ = ["DESCRIPTIONS", "build", "part_report", "render_markdown", "verdicts"]
