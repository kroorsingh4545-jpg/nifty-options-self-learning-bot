"""Study T2 simulator: one-year drawdowns of assumed defined-risk premium-selling shapes (pure).

Implements ``research/montecarlo/registration.py`` ``STUDY_T2`` (t2.v1). Two
strategies (S1 trades first each day, then S2), each with Rs 1,00,000. For
every trade the bot's guard is replayed: the budget is the smallest of the
risk per trade, the strategy's remaining daily loss allowance and the global
one; lots = floor(budget / max loss per lot); no lot means no trade. A trade's
rupee result is its outcome (in R, drawn from the shape) x R, R = lots x max
loss per lot. A strategy stops for the day after 3 losses in a row or once its
loss reaches the cap; both stop once their sum reaches the global cap.

Vectorised over paths (numpy); every scenario uses the registered seed, so a
result reproduces exactly. Nothing here reads market data or trades.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from research.montecarlo.registration import (
    DAYS,
    DD_LIMIT_PROB,
    DD_LIMIT_SHARE,
    EXPECTANCIES_R,
    GLOBAL_DAILY_CAP,
    MAX_CONSECUTIVE_LOSSES,
    MAX_LOSS_PER_LOT,
    MAX_MEDIAN_DD_DAYS,
    PATHS,
    REGIMES,
    RISK_PER_TRADE,
    SEED,
    SHAPES,
    STRATEGY_CAPITAL,
    STRATEGY_DAILY_CAP,
    STUDY_VERSION,
)

STRATEGIES = 2


@dataclass(frozen=True)
class Shape:
    win_prob: float
    max_loss_prob: float
    partial_r: float
    win_r: float  # solved
    max_loss_r: float = -1.0

    @classmethod
    def solved(cls, p: float, tau: float, x: float, expectancy: float, tail_multiple: float = 1.0) -> Shape:
        """Win size such that the mean outcome equals ``expectancy`` with the max loss at -1 R. The tail multiple
        (STRESS) then deepens the max loss AFTER solving, so a stressed shape is worse than its target."""
        if not (0 < p < 1 and 0 < tau < 1 and p + tau < 1 and -1 <= x <= 0):
            raise ValueError("invalid shape")
        win = (expectancy + tau - (1 - p - tau) * x) / p
        if win <= 0:
            raise ValueError("no positive win size reaches this expectancy")
        return cls(p, tau, x, win, -tail_multiple)

    def outcome(self, u: np.ndarray) -> np.ndarray:
        """Inverse-CDF draw: lowest uniforms are the max losses, then partial losses, then wins (so comonotonic
        draws make both strategies lose together)."""
        return np.where(u < self.max_loss_prob, self.max_loss_r,
                        np.where(u < self.max_loss_prob + (1 - self.win_prob - self.max_loss_prob), self.partial_r,
                                 self.win_r))

    @property
    def mean(self) -> float:
        partial = 1 - self.win_prob - self.max_loss_prob
        return self.win_prob * self.win_r + partial * self.partial_r + self.max_loss_prob * self.max_loss_r


@dataclass(frozen=True)
class Scenario:
    shape: str
    expectancy: float
    risk_per_trade: float
    max_loss_per_lot: float
    regime: str


def simulate(sc: Scenario, *, paths: int = PATHS, days: int = DAYS, seed: int = SEED,
             strategy_cap: float = STRATEGY_DAILY_CAP, global_cap: float = GLOBAL_DAILY_CAP,
             max_consecutive: int = MAX_CONSECUTIVE_LOSSES, shape: Shape | None = None,
             regime: tuple[int, float, str] | None = None) -> dict[str, np.ndarray]:
    """Daily P&L per strategy (paths x days x 2) and trades taken. Pure and seeded. ``shape`` / ``regime``
    override the registered ones (tests only)."""
    trades_per_day, tail, dependence = regime or REGIMES[sc.regime]
    if shape is None:
        p, tau, x = SHAPES[sc.shape]
        shape = Shape.solved(p, tau, x, sc.expectancy, tail)
    rng = np.random.default_rng(seed)
    pnl = np.zeros((paths, days, STRATEGIES))
    traded = np.zeros((paths, days, STRATEGIES), dtype=np.int32)
    for d in range(days):
        if dependence == "comonotonic":
            shared = rng.random((paths, trades_per_day))
            u = np.stack([shared, shared], axis=2)
        else:
            u = rng.random((paths, trades_per_day, STRATEGIES))
        loss_today = np.zeros((paths, STRATEGIES))
        streak = np.zeros((paths, STRATEGIES), dtype=np.int32)
        for s in range(STRATEGIES):  # S1's trades first, then S2's
            for k in range(trades_per_day):
                strat_left = strategy_cap - loss_today[:, s]
                glob_left = global_cap - loss_today.sum(axis=1)
                budget = np.minimum(sc.risk_per_trade, np.minimum(strat_left, glob_left))
                active = (streak[:, s] < max_consecutive) & (strat_left > 0) & (glob_left > 0)
                lots = np.where(active, np.floor(np.maximum(budget, 0.0) / sc.max_loss_per_lot + 1e-9), 0.0)
                r_rs = lots * sc.max_loss_per_lot
                result = shape.outcome(u[:, k, s]) * r_rs
                pnl[:, d, s] += result
                traded[:, d, s] += (lots > 0).astype(np.int32)
                loss_today[:, s] = np.maximum(0.0, -pnl[:, d, s])  # the guard counts the day's net loss
                lost = result < 0
                streak[:, s] = np.where(lots > 0, np.where(lost, streak[:, s] + 1, 0), streak[:, s])
    return {"pnl": pnl, "traded": traded}


def drawdowns(daily: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(max drawdown in rupees, longest spell in days) per path, for a (paths x days) daily P&L array. A spell
    starts the first day below the running peak (peak starts at 0) and ends on the recovery day (counted) or at
    the end."""
    cum = np.cumsum(daily, axis=1)
    peak = np.maximum.accumulate(np.concatenate([np.zeros((daily.shape[0], 1)), cum], axis=1), axis=1)[:, 1:]
    under = cum < peak - 1e-9
    depth = np.max(peak - cum, axis=1)
    longest = np.zeros(daily.shape[0], dtype=np.int64)
    run = np.zeros(daily.shape[0], dtype=np.int64)
    for d in range(daily.shape[1]):
        recovered = ~under[:, d] & (run > 0)
        longest = np.maximum(longest, np.where(recovered, run + 1, run))
        run = np.where(under[:, d], run + 1, 0)
    longest = np.maximum(longest, run)
    return depth, longest


def _q(a: np.ndarray, q: float) -> float:
    return round(float(np.quantile(a, q)), 2)


def summarise(sc: Scenario, sim: dict[str, np.ndarray], *, capital: float = STRATEGY_CAPITAL,
              strategy_cap: float = STRATEGY_DAILY_CAP, global_cap: float = GLOBAL_DAILY_CAP) -> dict[str, Any]:
    pnl, traded = sim["pnl"], sim["traded"]
    out: dict[str, Any] = {"shape": sc.shape, "expectancy_r": sc.expectancy, "risk_per_trade": sc.risk_per_trade,
                           "max_loss_per_lot": sc.max_loss_per_lot, "regime": sc.regime}
    per: dict[str, Any] = {}
    exceed_dd = []
    median_days = []
    for s, name in enumerate(("S1", "S2")):
        depth, longest = drawdowns(pnl[:, :, s])
        p_dd = float(np.mean(depth > DD_LIMIT_SHARE * capital))
        exceed_dd.append(p_dd)
        median_days.append(float(np.median(longest)))
        day_loss = -pnl[:, :, s]
        per[name] = {"max_dd_median": _q(depth, 0.5), "max_dd_p95": _q(depth, 0.95),
                     "max_dd_p95_pct": round(_q(depth, 0.95) / capital * 100, 2),
                     "p_dd_over_limit": round(p_dd, 4),
                     "longest_dd_days_median": _q(longest, 0.5), "longest_dd_days_p95": _q(longest, 0.95),
                     "share_days_at_cap": round(float(np.mean(day_loss >= strategy_cap - 1e-6)), 5),
                     "days_over_cap": int(np.sum(day_loss > strategy_cap + 1e-6)),
                     "trades_per_year_mean": round(float(traded[:, :, s].sum(axis=1).mean()), 1),
                     "days_without_trade_share": round(float(np.mean(traded[:, :, s] == 0)), 4),
                     "final_median": _q(pnl[:, :, s].sum(axis=1), 0.5),
                     "final_p05": _q(pnl[:, :, s].sum(axis=1), 0.05)}
    both = pnl.sum(axis=2)
    depth, longest = drawdowns(both)
    per["combined"] = {"max_dd_median": _q(depth, 0.5), "max_dd_p95": _q(depth, 0.95),
                       "max_dd_p95_pct": round(_q(depth, 0.95) / (2 * capital) * 100, 2),
                       "longest_dd_days_median": _q(longest, 0.5), "longest_dd_days_p95": _q(longest, 0.95),
                       "share_days_at_global_cap": round(float(np.mean(-both >= global_cap - 1e-6)), 5),
                       "days_over_global_cap": int(np.sum(-both > global_cap + 1e-6)),
                       "final_median": _q(both.sum(axis=1), 0.5), "final_p05": _q(both.sum(axis=1), 0.05)}
    out["result"] = per
    out["acceptable"] = bool(max(exceed_dd) <= DD_LIMIT_PROB and max(median_days) <= MAX_MEDIAN_DD_DAYS)
    out["fits_caps"] = bool(per["S1"]["days_over_cap"] == 0 and per["S2"]["days_over_cap"] == 0
                            and per["combined"]["days_over_global_cap"] == 0)
    return out


def scenarios() -> list[Scenario]:
    return [Scenario(shape, e, r, lot, regime) for regime in REGIMES for shape in SHAPES for e in EXPECTANCIES_R
            for lot in MAX_LOSS_PER_LOT for r in RISK_PER_TRADE]


def run(*, paths: int = PATHS, days: int = DAYS, progress: Any = None) -> dict[str, Any]:
    rows = []
    for i, sc in enumerate(scenarios()):
        rows.append(summarise(sc, simulate(sc, paths=paths, days=days)))
        if progress is not None and (i + 1) % 27 == 0:
            progress(f"T2: {i + 1} of {len(scenarios())} scenarios")
    largest: dict[str, Any] = {}
    largest_trading: dict[str, Any] = {}
    for regime in REGIMES:
        for shape in SHAPES:
            for lot in MAX_LOSS_PER_LOT:
                sel = [r for r in rows if r["regime"] == regime and r["shape"] == shape
                       and r["max_loss_per_lot"] == lot and r["expectancy_r"] == 0.0 and r["acceptable"]]
                ok = [r["risk_per_trade"] for r in sel]
                largest[f"{regime}|{shape}|{lot:.0f}"] = max(ok) if ok else None
                # a risk budget below one lot's max loss never trades: "acceptable" only because nothing happens
                trading = [r["risk_per_trade"] for r in sel if r["result"]["S1"]["trades_per_year_mean"] > 0]
                largest_trading[f"{regime}|{shape}|{lot:.0f}"] = max(trading) if trading else None
    fits = {f"{r['regime']}|{r['shape']}|{r['expectancy_r']}|{r['max_loss_per_lot']:.0f}": r["fits_caps"]
            for r in rows if r["risk_per_trade"] == max(RISK_PER_TRADE)}
    return {"version": STUDY_VERSION, "paths": paths, "days": days, "scenarios": rows,
            "largest_acceptable_risk_at_e0": largest, "largest_acceptable_risk_at_e0_trading": largest_trading,
            "rs3000_fits_caps": fits,
            "solved_win_r": {s: [round(Shape.solved(*SHAPES[s], e).win_r, 4) for e in EXPECTANCIES_R]
                             for s in SHAPES}}


def render(rep: dict[str, Any]) -> list[str]:
    out = [f"Study T2 ({rep['version']}): {rep['paths']:,} paths x {rep['days']} days; assumed shapes, not estimates",
           "", "Largest ACCEPTABLE risk per trade at expectancy 0 (regime | shape | max loss per lot):"]
    for k, v in rep["largest_acceptable_risk_at_e0"].items():
        t = rep["largest_acceptable_risk_at_e0_trading"][k]
        note = "" if v == t else f"  (counting only budgets that trade: {'none' if t is None else f'Rs {t:,.0f}'})"
        out.append(f"  {k}: {'none (Rs 1,000 already fails)' if v is None else f'Rs {v:,.0f}'}{note}")
    broken = [k for k, v in rep["rs3000_fits_caps"].items() if not v]
    out += ["", f"Rs 3,000 fits the daily caps in {len(rep['rs3000_fits_caps']) - len(broken)} of "
                f"{len(rep['rs3000_fits_caps'])} scenarios" + (f"; breaks in: {', '.join(broken)}" if broken else "")]
    out += ["", "Rs 3,000 per trade, expectancy 0 (per strategy p95 max DD Rs / % | median longest DD days | "
                "P(DD > 20 %)):"]
    for r in rep["scenarios"]:
        if r["risk_per_trade"] == 3000 and r["expectancy_r"] == 0.0:
            s1 = r["result"]["S1"]
            out.append(f"  {r['regime']:<8} {r['shape']:<19} lot max loss {r['max_loss_per_lot']:>5,.0f}: "
                       f"{s1['max_dd_p95']:>9,.0f} / {s1['max_dd_p95_pct']:>5.1f} % | "
                       f"{s1['longest_dd_days_median']:>5.0f} d | {s1['p_dd_over_limit']:.3f}")
    return out


__all__ = ["STRATEGIES", "Scenario", "Shape", "drawdowns", "render", "run", "scenarios", "simulate", "summarise"]
