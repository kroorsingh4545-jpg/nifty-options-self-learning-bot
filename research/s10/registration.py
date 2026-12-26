"""S10 design values, exactly as registered in docs/research/S10-prereg.md (s10.v1).

Changing any value here needs a new version (s10.v2) and a new registration.
"""

from __future__ import annotations

from datetime import date

VERSION = "s10.v1"
PREREG_FILE = "docs/research/S10-prereg.md"
#: the registration commit (owner choices of 26 Dec 2026), made before any S10 run
PREREG_COMMIT = "e1734ac"
FIRST_DRAFT_COMMIT = "a90e899"

#: HISTORY VERDICT part (1-minute history, ORB only)
VERDICT_FROM, VERDICT_TO = date(2022, 1, 1), date(2025, 12, 31)
#: information-only history after S9's TEST period (S9's TEST, 2026-01-01 .. 2026-12-17, is never loaded)
S9_TEST_FROM, S9_TEST_TO = date(2026, 1, 1), date(2026, 12, 17)
AFTER_S9_FROM = date(2026, 12, 18)

LOT_SIZE = 65
SHADOW_SIM_VERSION = "d2.1"

#: R1: the stop moves to break-even once the option is up this multiple of the entry price
BREAKEVEN_TRIGGER = 1.08
#: R2: whole bot (ORB + VWAP + EMA): at most this many entries a day; stop for the day after this many losses in a row
R2_MAX_ENTRIES = 2
R2_LOSSES_IN_A_ROW = 2
#: R3: share of the risk budget for the second trade after a winning first trade
R3_BUDGET_SHARE = 0.5

#: statistics
BOOTSTRAP_DRAWS = 10_000
BOOTSTRAP_SEED = 20261226
CI_LEVEL = 0.99
#: pass rule (b): drawdown at most this share of the current rules' drawdown, mean R not below the current rules'
DD_SHARE_MAX = 0.70

#: rule names
BASE, R1, R2, R2_CROSS_DAY, R3, R3_EXACT_HALF, R5A, R5B = (
    "CURRENT", "R1", "R2", "R2_CROSS_DAY", "R3", "R3_EXACT_HALF", "R5a", "R5b")
JUDGED_ON_HISTORY = (R1, R3, R5A, R5B)
JUDGED_ON_SHADOW = (R2,)
R4_SKIPPED = "SKIPPED: no BANKNIFTY data exists in the research store (index, options, any interval)"

__all__ = ["AFTER_S9_FROM", "BASE", "BOOTSTRAP_DRAWS", "BOOTSTRAP_SEED", "BREAKEVEN_TRIGGER", "CI_LEVEL",
           "DD_SHARE_MAX", "FIRST_DRAFT_COMMIT", "JUDGED_ON_HISTORY", "JUDGED_ON_SHADOW", "LOT_SIZE", "PREREG_COMMIT",
           "PREREG_FILE", "R1", "R2", "R2_CROSS_DAY", "R2_LOSSES_IN_A_ROW", "R2_MAX_ENTRIES", "R3", "R3_BUDGET_SHARE",
           "R3_EXACT_HALF", "R4_SKIPPED", "R5A", "R5B", "S9_TEST_FROM", "S9_TEST_TO", "SHADOW_SIM_VERSION",
           "VERDICT_FROM", "VERDICT_TO", "VERSION"]
