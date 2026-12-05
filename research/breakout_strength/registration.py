"""Pre-registered design of study S8: weak vs strong ORB breakouts (research only).

Fixed on 2026-12-05, BEFORE any money result by breakout strength was computed.
Already seen (study S7, docs/s7-day-filter-findings.md): how often breakouts of
each strength tercile closed back inside the range (2022-2026 pooled), the
strength tercile cut points of 2022-2024, and that false breakouts lose money
in hindsight. NOT seen: the estimated trade result by strength in any period.

The fingerprint of ``STUDY_S8`` is recorded in
``docs/s8-breakout-strength-preregistration.md`` and checked by
``tests/unit/test_breakout_strength_registered.py``. A change needs a new version.
The filter can only SAY NO: it skips a weak ORB signal; it never adds, forces,
resizes or changes a trade.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from typing import Any

STUDY_VERSION = "s8.v1"
REGISTERED_ON = date(2026, 12, 5)
FORWARD_FROM = date(2026, 12, 7)
SEED = 20261206
TRAIN_YEARS = (2022, 2023, 2024)
TEST_YEARS = (2025, 2026)
#: candidate thresholds: skip a signal whose strength is at or below this quantile of the TRAINING strengths
QUANTILES = (0.25, 1 / 3, 0.40, 0.50)

STUDY_S8: dict[str, Any] = {
    "version": STUDY_VERSION,
    "scope": "research only; Upstox data already stored; no Upstox call; never changes the PAPER bot, a strategy, a "
             "risk limit, a configuration value or an existing test; LIVE is never enabled",
    "already_seen": "S7: back-inside-the-range rates by strength tercile (2022-2026 pooled), the 2022-2024 tercile "
                    "cut points (0.1647, 0.2652 of the range width), false vs held breakouts' results in hindsight; "
                    "never the trade result by strength",
    "trades": "the S7 v2 ORB trades, reused unchanged: research.orb_study.setups.our_entries (parity-tested replica "
              "of the bot's orb_options rule) + research.orb_study.options.our_exit_long on an ESTIMATED long ATM "
              "option (Black-Scholes, India VIX as IV), 1 lot of 65, after our cost model; every signal its own "
              "trade; the S7 v2 session rule and expiry calendar; daily closes only through the close check",
    "strength": "(signal close - range high) / range width for a CE signal, (range low - signal close) / width for "
                "PE; range = the 09:15-09:29 opening range of the bot's rule; known at the signal candle's end (no "
                "look-ahead)",
    "candidates": "SKIP an ORB signal whose strength is at or below q, q = the 25 %, 33.3 %, 40 % or 50 % quantile "
                  "of the 2022-2024 ORB trades' strengths: 4 candidates",
    "split": {"train": "2022-01-01 .. 2024-12-31: quantiles and the choice use only these trades",
              "test": "2025-01-01 .. 2026-11-30: touched once, by the chosen candidate only; no re-tuning"},
    "primary_metric": "the per-trade result AFTER COSTS of the KEPT (stronger) trades, not the total: skipping "
                      "trades of a losing strategy always flatters the total (owner, 2026-12-05)",
    "selection_on_train": {
        "eligible": "on 2022-2024: (1) kept mean per trade above the unfiltered mean in each of 2022, 2023 and "
                    "2024; (2) the profit factor improves; (3) at most half the trades removed; (4) at least 30 "
                    "removed",
        "choice": "the eligible candidate with the largest (kept mean - unfiltered mean) per trade; none eligible -> "
                  "no filter ('strength does not help')",
    },
    "pass_rule_on_test": {
        "per_trade_by_year": "kept mean per trade after costs above the unfiltered mean per trade in 2025 AND in "
                             "2026, each separately",
        "profit_factor": "the kept trades' profit factor (2025-2026) is above the unfiltered one",
        "trade_share": "at most half of the 2025-2026 ORB trades removed",
        "bootstrap": "day-block bootstrap 95 % percentile interval of (kept mean - unfiltered mean) per trade "
                     "excludes zero (lower bound > 0); whole sessions resampled with replacement, 10,000 draws, "
                     "seed 20261206",
        "profitable_label": "reported with the verdict: the kept trades' own mean per trade and its bootstrap 95 % "
                             "interval; PASS AND PROFITABLE when that interval is above zero, PASS (STILL LOSING) "
                             "when the pass rule holds but the kept trades do not reliably make money",
    },
    "descriptive": ["by training strength tercile (WEAK / MEDIUM / STRONG, S7 cut points): trades, mean per trade, "
                    "win rate, average win / average loss, profit factor, by year, train and test",
                    "STRONG minus WEAK mean per trade on 2025-2026 with its day-block bootstrap 95 % interval",
                    "back-inside-the-range rates (15 / 30 min) by tercile, train and test"],
    "multiple_testing": "4 candidates screened on 2022-2024 (the chosen one's training numbers are optimistic); 1 "
                        "tested on 2025-2026, so no Bonferroni widening; anything chosen after seeing 2025-2026 is "
                        "POST-HOC",
    "limits": ["the replay only removes the skipped trade: in the bot, skipping a signal could leave the direction "
               "armed for a later signal, which this study never adds", "ESTIMATED option prices",
               "few trades (about 850 ORB trades in five years)", "2026 is a partial year (to 30 Nov)"],
    "after": "a pass only allows a forward shadow log ('would have skipped') with the owner's approval; nothing goes "
             "into the PAPER bot without the owner's approval and /audit-risk",
}


def fingerprint(study: dict[str, Any] = STUDY_S8) -> str:
    """SHA-256 of the canonical JSON of the study design."""
    return hashlib.sha256(json.dumps(study, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


#: the fingerprint recorded in docs/s8-breakout-strength-preregistration.md
REGISTERED_FINGERPRINT = "e2f9280fdc883e968a7fb93798c811c5b1320c416707554605f9383263312cb8"

__all__ = ["FORWARD_FROM", "QUANTILES", "REGISTERED_FINGERPRINT", "REGISTERED_ON", "SEED", "STUDY_S8",
           "STUDY_VERSION", "TEST_YEARS", "TRAIN_YEARS", "fingerprint"]
