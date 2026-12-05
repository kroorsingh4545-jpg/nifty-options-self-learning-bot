"""Pre-registered design of study S7: "no-trade day" filter + ORB false breakouts (research only).

Fixed on 2026-12-05, BEFORE any result of the study was computed (only the
data inventory was looked at: which instruments and date ranges are stored).
The fingerprint of ``STUDY_S7`` is recorded in
``docs/s7-day-filter-preregistration.md`` and checked by
``tests/unit/test_day_filter_registered.py``: changing any value fails that
test, so a design change can only happen as a NEW version with its own
registration. Anything found after seeing results is POST-HOC: it is reported
as such and only becomes a hypothesis for forward / shadow testing.

The filter can only SAY NO: on a day whose early conditions fall in a skip
bucket it removes a strategy's entries from the condition's known-at time on.
It never creates, forces, sizes or changes a trade.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from typing import Any

STUDY_VERSION = "s7.v1"
REGISTERED_ON = date(2026, 12, 5)
#: the only independent evidence after this study: forward shadow sessions on or after this day
FORWARD_FROM = date(2026, 12, 7)
SEED = 20261205

TRAIN_YEARS = (2022, 2023, 2024)
TEST_YEARS = (2025, 2026)

#: conditions tested on history: name -> (known-at time HH:MM, buckets)
CONDITIONS: dict[str, tuple[str, tuple[str, ...]]] = {
    "C1_GAP": ("09:16", ("SMALL", "NORMAL", "LARGE")),
    "C2_OR_WIDTH": ("09:30", ("NARROW", "NORMAL", "WIDE")),
    "C3_ER30": ("09:45", ("CHOP", "MIXED", "TREND")),
    "C3_PULSE": ("09:45", ("STRONG_TREND", "DEVELOPING", "WEAK", "RANGE_CHOP")),
    "C4_VIX_CHANGE": ("09:30", ("FALLING", "FLAT", "RISING")),
    "C5_EXPIRY": ("09:15", ("EXPIRY", "OTHER")),
}
STRATEGIES = ("ORB", "VWAP_EMA")

STUDY_S7: dict[str, Any] = {
    "version": STUDY_VERSION,
    "scope": "research only; Upstox data already stored in the research store (NIFTY 50 and India VIX 1-minute "
             "and daily) and the bot's recorded data in the trading database (read-only); no Upstox call; never "
             "changes the PAPER bot, a strategy, a risk limit, a configuration value or an existing test; LIVE "
             "is never enabled",
    "goal": "a filter that can only SAY NO: on days whose early conditions are unfavourable, skip new entries of "
            "one strategy (or both); it never creates or forces a trade; thresholds are relative (to the day's "
            "expected move or to the training distribution), never fixed points",
    "data": {
        "history": "NIFTY 50 index 1-minute candles, research store, 2022-01-03 .. last stored session "
                   "(2026-11-30 at registration)",
        "vix": "India VIX 1-minute and daily candles, research store",
        "daily_closes": "NIFTY daily closes ONLY through research.__main__._nifty_daily (the daily-close check, "
                        "research.audit.daily_close): a flagged close (30 Nov 2026, 26,150.55) is never used; the "
                        "day's last 1-minute close stands in",
        "session_rule": "the E1 / S1 rule: first bar 09:15, last bar 15:29, at least 370 of 375 one-minute bars; "
                        "every excluded session is listed",
        "lot_size": 65,
        "recorded": "trading database (read-only): orb_options signals and the bot's NIFTY 1-minute candles from "
                    "12 Nov 2026; research store: D2 shadow outcomes and shadow variant B rows",
    },
    "trades": {
        "ORB": "E1 H4, reused unchanged: research.orb_study.setups.our_entries (the parity-tested replica of the "
               "bot's orb_options rule, research.regime.orb) and research.orb_study.options.our_exit_long (the "
               "bot's premium stop / target / trailing, square-off 15:10) on an ESTIMATED long ATM option",
        "VWAP_EMA": "S1 H1(b), reused unchanged: research.vwap_study.signals on the INDEX PROXY 5-minute candles "
                    "(time-weighted VWAP, no volume filter) and research.vwap_study.exits.simulate with the BOT "
                    "exit on an ESTIMATED long ATM option",
        "common": "every signal is its own 1-lot trade (no risk gate), rupees per lot after our cost model; a "
                  "signal refused by the premium band is not a trade; option prices are Black-Scholes ESTIMATES "
                  "with India VIX as IV (E1 machinery); the weekly-expiry calendar as E1 / S1 with one correction: "
                  "an expiry that falls on a session excluded by the session rule (21 Oct 2025, Muhurat only) moves "
                  "to the previous full session (20 Oct 2025)",
    },
    "expected_move": "EM (index points) = previous NIFTY close (close-checked) x previous India VIX daily close / "
                     "100 / sqrt(252); a day without both previous values has every EM-based condition UNKNOWN",
    "conditions": {
        "C1_GAP": "|09:15 open - previous close| / EM; buckets by training terciles: SMALL / NORMAL / LARGE; "
                  "known at 09:16",
        "C2_OR_WIDTH": "(high - low of the 09:15-09:29 one-minute bars, all 15 present) / EM; training terciles: "
                       "NARROW / NORMAL / WIDE; known at 09:30",
        "C3_ER30": "Kaufman efficiency ratio of the 30 one-minute closes 09:15-09:44 "
                   "(research.regime.indicators.efficiency_ratio, n = 29, value at the 09:44 bar); training "
                   "terciles: CHOP / MIXED / TREND; known at 09:45",
        "C3_PULSE": "Momentum Pulse label (research.regime.pulse, components from research.regime.samples' "
                    "feature code with the research.yaml regime windows) at the 09:44 bar; percentile cutoffs "
                    "fitted on the training sessions' 09:44 features only; buckets STRONG_TREND / DEVELOPING / "
                    "WEAK / RANGE_CHOP (UNCERTAIN = UNKNOWN); known at 09:45",
        "C4_VIX_CHANGE": "India VIX at the 09:29 bar close (latest earlier minute if missing) / previous VIX daily "
                         "close - 1, signed; training terciles: FALLING / FLAT / RISING; known at 09:30",
        "C5_EXPIRY": "weekly-expiry day (corrected calendar above) vs every other day: EXPIRY / OTHER; known "
                     "before the open",
        "C6_FORWARD_ONLY": "not testable on history, designed for shadow only: (a) Upstox 1-minute PCR change "
                           "09:15 -> 09:45 of the nearest expiry (research store pcr_minutes, from the daily "
                           "pcr-oi download), buckets by terciles of the first 60 forward sessions, known at 09:46; "
                           "(b) GIFT Nifty overnight move: not available from Upstox, not designed",
        "terciles": "cut points = the 33.3 % and 66.7 % quantiles of the condition's value over the TRAINING "
                    "sessions (one value per session, 2022-2024); the same cut points are used on 2025-2026",
        "unknown": "a condition that cannot be computed on a day is UNKNOWN: the filter allows (never skips)",
    },
    "filter": {
        "candidate": "SKIP strategy S when condition C is in bucket b: every entry of S whose signal candle ends "
                     "at or after C's known-at time is removed; entries before the known-at time are kept",
        "candidates": "2 strategies x (3 + 3 + 3 + 4 + 3 + 2) buckets = 36 candidates, all reported",
        "never": "a filter never adds, forces, resizes or changes a trade",
    },
    "split": {
        "train": "2022-01-01 .. 2024-12-31: terciles, Pulse cutoffs and the filter choice use ONLY these sessions",
        "test": "2025-01-01 .. last stored session (2026-11-30): touched once, by the chosen filters only; no "
                "re-tuning after seeing it; both splits are reported",
    },
    "selection_on_train": {
        "eligible": "a candidate is eligible when on 2022-2024: (1) the filtered net total is above the unfiltered "
                    "one in each of 2022, 2023 and 2024; (2) the profit factor improves; (3) it removes at most "
                    "half of the strategy's training trades; (4) at least 30 trades are removed; (5) it is "
                    "SELECTIVE: the mean per trade of the kept trades is above the mean of all trades",
        "choice": "per strategy, the eligible candidate with the largest (mean kept - mean all) per trade; at most "
                  "one filter per strategy, so at most 2 filters; no eligible candidate -> no filter for that "
                  "strategy ('no early-day condition matters')",
    },
    "metrics": ["trades", "win rate", "average win / average loss", "profit factor", "net after costs (total and "
                "per trade)", "by calendar year", "for each strategy x condition x bucket, on train, test and all"],
    "pass_rule_on_test": {
        "net_by_year": "filtered net after costs above unfiltered in 2025 AND in 2026, each separately",
        "profit_factor": "the filtered profit factor (2025-2026) is above the unfiltered one",
        "trade_share": "the filter removes at most half of all 2025-2026 trades of that strategy",
        "bootstrap": "per-trade improvement = for every unfiltered trade, filtered result - unfiltered result "
                     "(0 when kept, -net when removed); its mean's day-block bootstrap 95 % percentile interval "
                     "excludes zero (lower bound > 0); 10,000 draws, seed 20261205",
        "selectivity_check": "reported next to the pass rule, not part of it: the day-block bootstrap 95 % "
                             "interval of (mean kept - mean all) per trade; a filter that passes the owner's rule "
                             "but fails this check is labelled PASS (NOT SELECTIVE): with a strategy that loses "
                             "on average, removing any share of its trades improves the total",
    },
    "multiple_testing": {
        "train": "36 candidates are screened on 2022-2024, so the chosen filter's training numbers are "
                 "optimistic by construction and are never evidence",
        "test": "at most 2 filters are tested once on 2025-2026; each pass is also checked with a Bonferroni "
                "interval (alpha = 0.05 / number of filters tested); a pass that fails it is labelled WEAK",
        "post_hoc": "anything chosen after seeing 2025-2026 is POST-HOC and only a forward / shadow hypothesis",
    },
    "false_breakouts": {
        "signals": "every ORB entry of the history (as 'trades.ORB', also those refused by the premium band) and "
                   "every recorded orb_options signal in the trading database since 12 Nov 2026 (range and closes "
                   "from the bot's recorded NIFTY 1-minute candles)",
        "false": "a 1-minute close back inside the opening range [low, high] within 15 / 30 minutes after the "
                 "signal candle's end (bars closing at end + 1 .. end + 15 / 30 minutes, inside the session)",
        "strength": "(signal close - range high) / range width for CE, (range low - close) / width for PE; "
                    "training terciles WEAK / MEDIUM / STRONG (instead of the fixed +5 points buffer)",
        "by": "overall, by year, by strength tercile and by C1 gap bucket; difference STRONG - WEAK in the 30-minute "
              "false rate with a day-block bootstrap 95 % interval; the estimated trade result of false vs "
              "held breakouts (descriptive)",
        "variant_b": "shadow variant B (30-minute retest, sv.v1) rows so far, beside the D2 ORB outcomes of the "
                     "same period (descriptive only: far too few trades)",
        "status": "descriptive; no pass rule; any rule built on it is a forward / shadow hypothesis",
    },
    "shadow_gate_design": {
        "function": "research.day_filter.gate.decide: from a day's early-session features and the chosen filters, "
                    "ALLOW / SKIP per strategy with the reasons and the known-at time",
        "plan": "log the decision every session for 4-6 weeks ('would have skipped'), next to the D2 shadow "
                "outcomes, WITHOUT blocking any trade; no change to the bot until the owner approves after the "
                "shadow period, with /audit-risk",
    },
    "risks": ["overfitting (36 candidates, one history)", "few trades per bucket", "INDEX PROXY for VWAP+EMA (no "
              "volume, time-weighted VWAP)", "ESTIMATED option prices (Black-Scholes, VIX as IV)",
              "2026 is a partial year (to 30 Nov)"],
}


def fingerprint(study: dict[str, Any] = STUDY_S7) -> str:
    """SHA-256 of the canonical JSON of the study design."""
    return hashlib.sha256(json.dumps(study, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


#: the fingerprint recorded in docs/s7-day-filter-preregistration.md
REGISTERED_FINGERPRINT = "214e792a8bc29cc50bd3def0ff456ccc9282b5719b65e59515fbc58edad6701d"

__all__ = ["CONDITIONS", "FORWARD_FROM", "REGISTERED_FINGERPRINT", "REGISTERED_ON", "SEED", "STRATEGIES",
           "STUDY_S7", "STUDY_VERSION", "TEST_YEARS", "TRAIN_YEARS", "fingerprint"]
