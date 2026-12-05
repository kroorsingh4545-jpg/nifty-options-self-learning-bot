"""Pre-registered design of study T2: Monte Carlo drawdowns of defined-risk premium selling (research only).

Fixed on 2026-12-05, BEFORE any simulation was run. The loss SHAPES below are
assumptions, not estimates: we have no reliable result for hedged premium
selling (E1's credit spreads are ESTIMATED with a pricer that study T1 checks).
The question is only whether our fixed sizing and loss caps keep drawdowns
tolerable IF such a strategy had one of these shapes; it says nothing about
whether any strategy makes money.

The fingerprint of ``STUDY_T2`` is recorded in
``docs/t2-montecarlo-preregistration.md`` and checked by
``tests/unit/test_montecarlo_registered.py``. A change needs a new version.
The study informs sizing only; it never changes a limit, a size or a config.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from typing import Any

STUDY_VERSION = "t2.v1"
REGISTERED_ON = date(2026, 12, 5)
SEED = 20261208
PATHS = 10_000
DAYS = 250  # one trading year

#: outcome shapes per trade, in units of R = the position's max loss in rupees at entry (after costs):
#: (win probability, full-max-loss probability, partial-loss level); the win size is SOLVED so the expectancy
#: per trade equals the scenario's target
SHAPES: dict[str, tuple[float, float, float]] = {
    "CREDIT_SPREAD_HELD": (0.70, 0.10, -0.50),
    "IRON_FLY_LEG_STOPS": (0.45, 0.03, -0.35),
    "FAR_OTM_WIDE_STOP": (0.85, 0.04, -0.60),
}
EXPECTANCIES_R = (-0.05, 0.0, 0.05)
#: rupees: the bot's PAPER per-trade ceiling and smaller candidates (never above it)
RISK_PER_TRADE = (1_000.0, 1_500.0, 2_000.0, 3_000.0)
#: rupees of max loss per lot of the hedged structure (granularity: lots = floor(budget / this))
MAX_LOSS_PER_LOT = (1_000.0, 2_000.0, 3_000.0)
STRATEGY_CAPITAL = 100_000.0
STRATEGY_DAILY_CAP = 5_000.0
GLOBAL_DAILY_CAP = 10_000.0
MAX_CONSECUTIVE_LOSSES = 3
#: scenario family: (trades per strategy per day, tail multiple of R, same-day dependence of the two strategies)
REGIMES: dict[str, tuple[int, float, str]] = {
    "BASE": (1, 1.00, "independent"),
    "SAME_DAY": (1, 1.00, "comonotonic"),
    "STRESS": (4, 1.25, "comonotonic"),
}
DD_LIMIT_SHARE = 0.20  # of strategy capital
DD_LIMIT_PROB = 0.05
MAX_MEDIAN_DD_DAYS = 60

STUDY_T2: dict[str, Any] = {
    "version": STUDY_VERSION,
    "scope": "research only; synthetic draws from assumed shapes; no market data, no Upstox call; never changes "
             "the PAPER bot, a strategy, a risk limit, a configuration value or an existing test; LIVE is never "
             "enabled",
    "question": "with two defined-risk premium-selling strategies (an S1-like morning and an S2-like afternoon one, "
                "Rs 1,00,000 each), our Rs 5,000 strategy and Rs 10,000 global daily caps and a fixed rupee risk "
                "per trade, how deep and how long are the one-year drawdowns for each assumed loss shape, and which "
                "risk per trade keeps them inside the limits below?",
    "shapes": {name: {"win_prob": p, "max_loss_prob": tau, "partial_loss_r": x,
                      "partial_prob": round(1 - p - tau, 6), "win_r": "solved so E[outcome] = target"}
               for name, (p, tau, x) in SHAPES.items()},
    "expectancy_targets_r": list(EXPECTANCIES_R),
    "risk_per_trade_rs": list(RISK_PER_TRADE),
    "max_loss_per_lot_rs": list(MAX_LOSS_PER_LOT),
    "sizing": "the bot's guard replayed per trade: budget = min(risk per trade, strategy cap - the strategy's loss "
              "so far today, global cap - both strategies' loss so far today); lots = floor(budget / max loss per "
              "lot); no lot -> no trade; R = lots x max loss per lot; a trade's rupee result = outcome (in R) x R",
    "guard": f"strategy paused for the day after {MAX_CONSECUTIVE_LOSSES} losses in a row; the strategy stops for "
             f"the day once its loss reaches Rs {STRATEGY_DAILY_CAP:,.0f}, both once the sum reaches Rs "
             f"{GLOBAL_DAILY_CAP:,.0f}; trades are sequential (no two open at once); S1 trades before S2 each day",
    "regimes": {name: {"trades_per_strategy_per_day": n, "max_loss_multiple": m, "dependence": dep}
                for name, (n, m, dep) in REGIMES.items()},
    "dependence": "independent: separate uniform draws; comonotonic: the two strategies' k-th trade of a day share "
                  "one uniform draw (both lose on the same days)",
    "simulation": f"{PATHS:,} paths x {DAYS} trading days, numpy default_rng(seed {SEED}); every scenario uses the "
                  f"same seed",
    "outputs": ["per strategy and combined: max drawdown in rupees and % of capital (median, 95th percentile)",
                "longest drawdown duration in trading days, peak to recovery or the year's end (median, 95th pct)",
                "share of days a strategy cap / the global cap was reached; days with a loss above a cap",
                "final P&L (median, 5th percentile)"],
    "acceptable": f"a risk per trade is ACCEPTABLE for a (shape, max loss per lot, regime) at expectancy 0 when "
                  f"P(one-year max drawdown of a strategy > {DD_LIMIT_SHARE:.0%} of its capital) <= "
                  f"{DD_LIMIT_PROB:.0%} AND the median longest drawdown lasts <= {MAX_MEDIAN_DD_DAYS} trading days; "
                  f"reported: the largest acceptable risk per trade (none if Rs 1,000 already fails)",
    "cap_check": "Rs 3,000 FITS the caps for a scenario when no simulated day loses more than Rs 5,000 for a "
                 "strategy or Rs 10,000 overall (possible only with the 1.25 x tail in STRESS)",
    "limits": ["the shapes are assumptions, not measured results", "trades are independent across days (no "
               "volatility clustering)", "R includes costs by assumption", "no intraday open-trade stop-risk "
               "interplay (sequential trades)", "lot granularity only through max loss per lot"],
    "after": "informs a later sizing decision by the owner; nothing changes the PAPER bot without the owner's "
             "approval and /audit-risk",
}


def fingerprint(study: dict[str, Any] = STUDY_T2) -> str:
    """SHA-256 of the canonical JSON of the study design."""
    return hashlib.sha256(json.dumps(study, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


#: the fingerprint recorded in docs/t2-montecarlo-preregistration.md
REGISTERED_FINGERPRINT = "deccdf16ddfef384731225c027566827e5bd398279a52094251b9eda756fb6a2"

__all__ = ["DAYS", "DD_LIMIT_PROB", "DD_LIMIT_SHARE", "EXPECTANCIES_R", "GLOBAL_DAILY_CAP", "MAX_CONSECUTIVE_LOSSES",
           "MAX_LOSS_PER_LOT", "MAX_MEDIAN_DD_DAYS", "PATHS", "REGIMES", "REGISTERED_FINGERPRINT", "REGISTERED_ON",
           "RISK_PER_TRADE", "SEED", "SHAPES", "STRATEGY_CAPITAL", "STRATEGY_DAILY_CAP", "STUDY_T2", "STUDY_VERSION",
           "fingerprint"]
