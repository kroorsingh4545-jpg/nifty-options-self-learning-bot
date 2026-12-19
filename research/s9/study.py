"""S9 study: selection on VALIDATION, walk-forward, the one TEST run and the
A-D pass rule (PREREGISTRATION.md sections 3, 7, 8, 9 and 10).

Pure: the composition root (``research/__main__.py``) loads the sessions,
builds the decision rows and passes ``trade_net`` (E1's estimated long-ATM
result for one decision point). Nothing here reads a file or the network.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

import numpy as np

from research.s9.features import DECISION_TIMES, FEATURES, DecisionRow
from research.s9.models import (
    BOOSTED_GRID,
    LOGISTIC_GRID,
    Model,
    accuracy,
    block_bootstrap_accuracy,
    coin_flip_log_loss,
    log_loss,
    make,
)

PREREG_COMMIT = "f9c89af"
TRAIN = (date(2022, 1, 1), date(2024, 12, 31))
VALIDATION = (date(2025, 1, 1), date(2025, 12, 31))
TEST_FROM = date(2026, 1, 1)
MIN_ACCURACY = 0.53
MIN_CI_LOW = 0.50
MIN_PROFIT_FACTOR = 1.1
MIN_WORKING_QUARTERS = 3
CONFIDENT = 0.60
GRIDS = {"logistic": LOGISTIC_GRID, "boosted": BOOSTED_GRID}
FAMILY_NAMES = {"logistic": "logistic regression", "boosted": "gradient boosting (LightGBM)"}

TradeNet = Callable[[DecisionRow, int], float | None]


@dataclass
class Dataset:
    rows: list[DecisionRow]
    x: np.ndarray
    y: np.ndarray
    day: np.ndarray  # date ordinals

    @classmethod
    def of(cls, rows: Sequence[DecisionRow]) -> Dataset:
        rs = list(rows)
        x = np.array([[r.x[f] for f in FEATURES] for r in rs], dtype=float).reshape(len(rs), len(FEATURES))
        return cls(rs, x, np.array([r.y for r in rs], dtype=int), np.array([r.day.toordinal() for r in rs]))

    def between(self, lo: date, hi: date) -> Dataset:
        keep = (self.day >= lo.toordinal()) & (self.day <= hi.toordinal())
        return Dataset([r for r, k in zip(self.rows, keep, strict=True) if k], self.x[keep], self.y[keep],
                       self.day[keep])

    def __len__(self) -> int:
        return len(self.rows)


def quarter_bounds(year: int, q: int) -> tuple[date, date]:
    start = date(year, 3 * q - 2, 1)
    end = date(year + 1, 1, 1) if q == 4 else date(year, 3 * q + 1, 1)
    return start, date.fromordinal(end.toordinal() - 1)


def _fit(family: str, settings: dict[str, Any], d: Dataset) -> Model:
    return make(family, settings).fit(d.x, d.y)


def select(train: Dataset, valid: Dataset) -> dict[str, Any]:
    """Every candidate fitted on TRAIN, scored on VALIDATION; the best per family and overall (log-loss)."""
    cands: list[dict[str, Any]] = []
    best: dict[str, dict[str, Any]] = {}
    for family, grid in GRIDS.items():
        for settings in grid:
            p = _fit(family, settings, train).predict(valid.x)
            c = {"family": family, "settings": settings, "valid_log_loss": round(log_loss(valid.y, p), 5),
                 "valid_accuracy": round(accuracy(valid.y, p), 4)}
            cands.append(c)
            if family not in best or c["valid_log_loss"] < best[family]["valid_log_loss"]:
                best[family] = c
    overall = min(best.values(), key=lambda c: c["valid_log_loss"])
    return {"candidates": cands, "best_per_family": best, "best": overall}


def walk_forward(data: Dataset, chosen: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Each quarter 2023-Q1 .. 2025-Q4 scored by each family's chosen setting fitted on all earlier data."""
    out = []
    for year in (2023, 2024, 2025):
        for q in (1, 2, 3, 4):
            lo, hi = quarter_bounds(year, q)
            fit_on = data.between(TRAIN[0], date.fromordinal(lo.toordinal() - 1))
            part = data.between(lo, hi)
            if not len(part):
                continue
            row: dict[str, Any] = {"quarter": f"{year}-Q{q}", "points": len(part),
                                   "up_share": round(float(part.y.mean()), 4)}
            for family, c in chosen.items():
                p = _fit(family, c["settings"], fit_on).predict(part.x)
                row[family] = {"accuracy": round(accuracy(part.y, p), 4), "log_loss": round(log_loss(part.y, p), 5)}
            out.append(row)
    return out


def validation_stage(data: Dataset, *, skipped: Sequence[dict[str, str]], dropped: dict[str, int]) -> dict[str, Any]:
    """TRAIN / VALIDATION / walk-forward only (no 2026 row may be passed in)."""
    if len(data) and max(data.day) >= TEST_FROM.toordinal():
        raise ValueError("the validation stage must not see TEST rows")
    train, valid = data.between(*TRAIN), data.between(*VALIDATION)
    sel = select(train, valid)
    return {"stage": "validation", "prereg_commit": PREREG_COMMIT,
            "points": {"train": len(train), "validation": len(valid)},
            "up_share": {"train": round(float(train.y.mean()), 4), "validation": round(float(valid.y.mean()), 4)},
            "selection": sel, "walk_forward": walk_forward(data, sel["best_per_family"]),
            "skipped_sessions": list(skipped), "dropped_points": dropped}


def profit_factor(nets: Sequence[float]) -> float:
    wins = sum(n for n in nets if n > 0)
    losses = -sum(n for n in nets if n < 0)
    if losses == 0:
        return math.inf if wins > 0 else 0.0
    return wins / losses


def pass_rule(*, accuracy: float, ci_low: float, log_loss_model: float, log_loss_coin: float, log_loss_up: float,
              net: float, profit_factor: float, quarters: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """PREREGISTRATION.md section 9: PASS only when A, B, C and D all hold."""
    a = accuracy >= MIN_ACCURACY and ci_low > MIN_CI_LOW
    b = log_loss_model < log_loss_coin and log_loss_model < log_loss_up
    c = net > 0 and profit_factor > MIN_PROFIT_FACTOR
    working = [q["quarter"] for q in quarters if q["accuracy"] > 0.5 and q["net"] > 0]
    d = len(working) >= MIN_WORKING_QUARTERS
    return {"A": a, "B": b, "C": c, "D": d, "working_quarters": working,
            "verdict": "PASS" if a and b and c and d else "FAIL"}


def _acc_table(y: np.ndarray, p: np.ndarray, keys: Sequence[Any]) -> list[dict[str, Any]]:
    out = []
    karr = np.array([str(k) for k in keys])
    for k in dict.fromkeys(karr.tolist()):
        sel = karr == k
        out.append({"group": k, "points": int(sel.sum()), "accuracy": round(accuracy(y[sel], p[sel]), 4)})
    return out


def final_stage(data: Dataset, test: Dataset, trade_net: TradeNet, *, skipped: Sequence[dict[str, str]],
                dropped: dict[str, int]) -> dict[str, Any]:
    """The one TEST run: select on VALIDATION, refit on 2022-2025, predict 2026, apply A-D."""
    rep = validation_stage(data, skipped=skipped, dropped=dropped)
    rep["stage"] = "final"
    best = rep["selection"]["best"]
    fit_on = data.between(TRAIN[0], VALIDATION[1])
    model = _fit(best["family"], best["settings"], fit_on)
    p = model.predict(test.x)
    y = test.y
    correct = ((p > 0.5).astype(int) == y)
    acc = float(correct.mean())
    ci = block_bootstrap_accuracy(correct, test.day)
    up_rate = float(fit_on.y.mean())
    ll_model, ll_coin = log_loss(y, p), coin_flip_log_loss()
    ll_up = log_loss(y, np.full(y.shape, up_rate))
    nets: list[float] = []
    by_quarter: dict[int, list[float]] = {1: [], 2: [], 3: [], 4: []}
    unpriced = 0
    for r, pr in zip(test.rows, p, strict=True):
        n = trade_net(r, 1 if pr > 0.5 else -1)
        if n is None:
            unpriced += 1
            continue
        nets.append(n)
        by_quarter[(r.day.month - 1) // 3 + 1].append(n)
    quarters = []
    q_of = np.array([(r.day.month - 1) // 3 + 1 for r in test.rows])
    for q in (1, 2, 3, 4):
        sel = q_of == q
        if not sel.any():
            continue
        quarters.append({"quarter": f"2026-Q{q}", "points": int(sel.sum()),
                         "accuracy": round(accuracy(y[sel], p[sel]), 4),
                         "net": round(sum(by_quarter[q]), 2), "trades": len(by_quarter[q])})
    pf = profit_factor(nets)
    total = float(sum(nets))
    verdict = pass_rule(accuracy=acc, ci_low=ci[0], log_loss_model=ll_model, log_loss_coin=ll_coin,
                        log_loss_up=ll_up, net=total, profit_factor=pf, quarters=quarters)
    rv_cuts = np.quantile(data.between(*TRAIN).x[:, FEATURES.index("rv30")], [1 / 3, 2 / 3])
    rv = test.x[:, FEATURES.index("rv30")]
    bucket = np.where(rv <= rv_cuts[0], "low", np.where(rv <= rv_cuts[1], "medium", "high"))
    conf = np.maximum(p, 1 - p) > CONFIDENT
    order = {t.strftime("%H:%M"): i for i, t in enumerate(DECISION_TIMES)}
    by_time = sorted(_acc_table(y, p, [r.t.strftime("%H:%M") for r in test.rows]), key=lambda g: order[g["group"]])
    rep["test"] = {
        "model": {"family": best["family"], "settings": best["settings"]},
        "points": len(test), "sessions": int(np.unique(test.day).size),
        "first": str(test.rows[0].day) if test.rows else None, "last": str(test.rows[-1].day) if test.rows else None,
        "accuracy": round(acc, 4), "ci95": [round(ci[0], 4), round(ci[1], 4)],
        "log_loss": {"model": round(ll_model, 5), "coin_flip": round(ll_coin, 5), "always_up": round(ll_up, 5)},
        "baselines": {"coin_flip_accuracy": 0.5, "always_up_accuracy": round(float(y.mean()), 4),
                      "always_up_probability": round(up_rate, 4)},
        "trading": {"trades": len(nets), "unpriced": unpriced, "net": round(total, 2),
                    "profit_factor": None if math.isinf(pf) else round(pf, 3),
                    "mean_net_per_trade": round(total / len(nets), 2) if nets else None,
                    "win_share": round(sum(1 for n in nets if n > 0) / len(nets), 4) if nets else None},
        "quarters": quarters, "verdict": verdict,
        "extra": {"by_time": by_time,
                  "by_volatility": _acc_table(y, p, bucket.tolist()),
                  "rv30_cuts_from_train": [float(v) for v in rv_cuts],
                  "confident": {"points": int(conf.sum()),
                                "accuracy": round(accuracy(y[conf], p[conf]), 4) if conf.any() else None},
                  "importance": model.importance(FEATURES)},
    }
    return rep


# --------------------------------------------------------------------------- #
# Markdown
# --------------------------------------------------------------------------- #


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{100 * x:.1f} %"


def _rs(x: float | None) -> str:
    return "n/a" if x is None else f"Rs {x:,.0f}"


def beginner_summary(t: dict[str, Any]) -> list[str]:
    v, tr = t["verdict"], t["trading"]
    name = FAMILY_NAMES[t["model"]["family"]]
    failed = [k for k in ("A", "B", "C", "D") if not v[k]]
    made = "made" if tr["net"] > 0 else "lost"
    lines = [f"**{v['verdict']}.** On 2026 data it had never seen, the best model ({name}) called NIFTY's "
             f"next-30-minute direction right {_pct(t['accuracy'])} of the time (a coin flip gets 50 %; 95 % range "
             f"{_pct(t['ci95'][0])} to {_pct(t['ci95'][1])}).",
             f"Trading every call with 1 lot of an ATM option for 30 minutes would have {made} "
             f"{_rs(abs(tr['net']))} after costs over {tr['trades']:,} trades (profit factor "
             f"{tr['profit_factor'] if tr['profit_factor'] is not None else 'n/a'})."]
    if v["verdict"] == "PASS":
        lines.append("All four pre-registered tests (A-D) passed: the edge looks real on unseen data, but it is one "
                     "year; paper-trade it before any real use.")
    else:
        lines.append(f"It failed test(s) {', '.join(failed)} of the pre-registered rule, so the answer is no: these "
                     "models do not predict 30-minute direction well enough to trade after costs.")
        lines.append("Meaning: do not use an ML direction call as a trading signal; the bot's ML filter stays off.")
    return lines


def render_markdown(rep: dict[str, Any]) -> str:
    sel = rep["selection"]
    out: list[str] = ["# S9 - Honest ML direction test: report", ""]
    t = rep.get("test")
    if t is not None:
        out += beginner_summary(t) + [""]
    else:
        out += ["**Validation stage only: the 2026 TEST has not been run.**", ""]
    out += [f"Pre-registration: `research/s9/PREREGISTRATION.md`, commit `{rep['prereg_commit']}` (before any 2026 "
            "result).", ""]
    if t is not None:
        v = t["verdict"]
        out += ["## Verdict (pre-registered A-D, 2026 TEST)", "",
                "| Test | Rule | Result | Pass |", "|---|---|---|---|",
                f"| A | accuracy >= 53 % and 95 % CI low > 50 % | {_pct(t['accuracy'])} (CI {_pct(t['ci95'][0])} .. "
                f"{_pct(t['ci95'][1])}) | {'yes' if v['A'] else 'no'} |",
                f"| B | log-loss below both baselines | model {t['log_loss']['model']} vs coin "
                f"{t['log_loss']['coin_flip']}, always-up {t['log_loss']['always_up']} | {'yes' if v['B'] else 'no'} |",
                f"| C | net after costs > 0 and profit factor > 1.1 | {_rs(t['trading']['net'])}, PF "
                f"{t['trading']['profit_factor']} | {'yes' if v['C'] else 'no'} |",
                f"| D | works in >= 3 of 4 quarters | {len(v['working_quarters'])} "
                f"({', '.join(v['working_quarters']) or 'none'}) | {'yes' if v['D'] else 'no'} |",
                f"| | **verdict** | | **{v['verdict']}** |", "",
                f"Best model (picked on 2025): {FAMILY_NAMES[t['model']['family']]} `{t['model']['settings']}`, "
                f"refit on 2022-2025. TEST: {t['points']:,} decision points on {t['sessions']} sessions "
                f"({t['first']} .. {t['last']}).", "",
                "## 2026 by quarter", "", "| Quarter | Points | Accuracy | Trades | Net after costs |",
                "|---|---|---|---|---|"]
        out += [f"| {q['quarter']} | {q['points']:,} | {_pct(q['accuracy'])} | {q['trades']:,} | {_rs(q['net'])} |"
                for q in t["quarters"]]
        tr = t["trading"]
        out += ["", "## Trading rule (1 lot ATM, approximated as in E1, every decision point)", "",
                f"Trades {tr['trades']:,} (not priced: {tr['unpriced']}), net {_rs(tr['net'])}, mean per trade "
                f"{_rs(tr['mean_net_per_trade'])}, winning share {_pct(tr['win_share'])}, profit factor "
                f"{tr['profit_factor']}.", "",
                "## Baselines on 2026", "",
                f"Coin flip: accuracy 50 %, log-loss {t['log_loss']['coin_flip']}. Always up: accuracy "
                f"{_pct(t['baselines']['always_up_accuracy'])}, log-loss {t['log_loss']['always_up']} (probability "
                f"{t['baselines']['always_up_probability']} = up-share of 2022-2025).", "",
                "## Also reported (not part of the verdict)", "", "Accuracy by decision time:", "",
                "| Time | Points | Accuracy |", "|---|---|---|"]
        ex = t["extra"]
        out += [f"| {g['group']} | {g['points']} | {_pct(g['accuracy'])} |" for g in ex["by_time"]]
        out += ["", "Accuracy by volatility bucket (rv30 terciles from TRAIN):", "",
                "| Bucket | Points | Accuracy |", "|---|---|---|"]
        out += [f"| {g['group']} | {g['points']} | {_pct(g['accuracy'])} |" for g in ex["by_volatility"]]
        out += ["", f"Confidence > 60 %: {ex['confident']['points']:,} points, accuracy "
                    f"{_pct(ex['confident']['accuracy'])}.", "", "Feature importance (best model):", "",
                "| Feature | Importance |", "|---|---|"]
        out += [f"| {k} | {val} |" for k, val in sorted(ex["importance"].items(), key=lambda kv: -abs(kv[1]))]
        out += [""]
    out += ["## Model selection on VALIDATION (2025)", "",
            f"Points: train {rep['points']['train']:,}, validation {rep['points']['validation']:,}. Up-share: train "
            f"{_pct(rep['up_share']['train'])}, validation {_pct(rep['up_share']['validation'])}. Coin-flip log-loss "
            f"{coin_flip_log_loss():.5f}.", "",
            "| Family | Settings | Validation log-loss | Validation accuracy |", "|---|---|---|---|"]
    out += [f"| {c['family']} | `{c['settings']}` | {c['valid_log_loss']} | {_pct(c['valid_accuracy'])} |"
            for c in sel["candidates"]]
    b = sel["best"]
    out += ["", f"Best: {FAMILY_NAMES[b['family']]} `{b['settings']}` (validation log-loss {b['valid_log_loss']}).", "",
            "## Walk-forward by quarter (stability only)", "",
            "| Quarter | Points | Up-share | Logistic acc | Logistic log-loss | Boosted acc | Boosted log-loss |",
            "|---|---|---|---|---|---|---|"]
    for w in rep["walk_forward"]:
        lg, bo = w["logistic"], w["boosted"]
        out.append(f"| {w['quarter']} | {w['points']:,} | {_pct(w['up_share'])} | {_pct(lg['accuracy'])} | "
                   f"{lg['log_loss']} | {_pct(bo['accuracy'])} | {bo['log_loss']} |")
    out += ["", "## Data", "",
            "NIFTY 50 index 1-minute bars (no futures history in the store; the index has no volume, so "
            "`dist_twap` stands in for VWAP distance). PCR / OI exist only from 2026-11-16 (all inside TEST) and are "
            "not used by any model. Inside a feature window a missing minute is carried forward from the last "
            "earlier minute.", "",
            f"Dropped decision points: {rep['dropped_points']}.", "",
            f"Skipped sessions ({len(rep['skipped_sessions'])}):", ""]
    out += [f"- {s['day']}: {s['reason']}" for s in rep["skipped_sessions"]]
    return "\n".join(out) + "\n"


__all__ = ["PREREG_COMMIT", "Dataset", "beginner_summary", "final_stage", "pass_rule", "profit_factor",
           "quarter_bounds", "render_markdown", "select", "validation_stage", "walk_forward"]
