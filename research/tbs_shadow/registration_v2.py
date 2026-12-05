"""Pre-registered design tbs.v2 of the TBS shadow simulators: S1 / S2 judged per 1 lot, in rupees and in R.

Fixed on 2026-12-05 by owner decision, BEFORE any v2 variant was run. tbs.v1 (``registration.py``) stays
registered and unchanged.
Already seen: the tbs.v1 run on 14 sessions (16 Nov - 4 Dec), including its DESCRIPTIVE 1-lot outcomes, which are
close to variants S1a and S2b here; T1 and T2. So those sessions are reported as SEEN only, and the judgement uses
only sessions from ``EVAL_FIRST_SESSION`` (the first session after this registration, also the first with the
wider recording of far strikes).

There is no budget gate: every variant is simulated at exactly 1 lot. Sizing is decided later from the Monte Carlo
study (T2); nothing here sizes, places or simulates an order in the bot. S1 and S2 are not bot strategies.
The fingerprint of ``STUDY_TBS_V2`` is in ``docs/tbs-shadow-v2-preregistration.md`` and checked by
``tests/unit/test_tbs_shadow_v2_registered.py``. A change needs a new version.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from typing import Any

from research.tbs_shadow.registration import (
    EXIT_TIME,
    MONITOR_SECONDS,
    S1_ENTRY,
    S1_LEG_STOP,
    S1_WING_STRIKES,
    S2_DELTA_RANGE,
    S2_DELTA_TARGET,
    S2_ENTRY,
    S2_LEG_STOP,
    S2_WING_STRIKES,
)

STUDY_VERSION = "tbs.v2"
REGISTERED_ON = date(2026, 12, 5)
FIRST_SESSION = date(2026, 11, 12)
#: the judgement uses only sessions from here (the first session after this registration)
EVAL_FIRST_SESSION = date(2026, 12, 7)
LOTS = 1
MIN_SESSIONS = 40
SEED = 20261209
DRAWS = 10_000
#: Bonferroni over the five variants: 0.05 / 5 = 0.01 two-sided, i.e. a 99 % interval
CONFIDENCE = 0.99

#: variant -> (strategy, sides, per-side stop or None, position stop)
VARIANTS: dict[str, tuple[str, str, float | None, str]] = {
    "S1a": ("S1", "BOTH", S1_LEG_STOP, "RISK"),
    "S1b": ("S1", "BOTH", None, "MAX_LOSS"),
    "S2a_CALL": ("S2", "CALL", S2_LEG_STOP, "RISK"),
    "S2a_PUT": ("S2", "PUT", S2_LEG_STOP, "RISK"),
    "S2b": ("S2", "BOTH", S2_LEG_STOP, "RISK"),
}

STUDY_TBS_V2: dict[str, Any] = {
    "version": STUDY_VERSION,
    "scope": "research SHADOW only; recorded quotes only; no Upstox call; never places, sends or simulates an "
             "order in the bot; never changes the PAPER bot, a strategy, a risk limit or a configuration value; "
             "S1 and S2 are not bot strategies; LIVE is never enabled",
    "question": "per 1 lot, after recorded bid / ask fills, slippage and charges, does any hedged S1 / S2 variant "
                "earn a positive mean R?",
    "already_seen": "tbs.v1 on 16 Nov - 4 Dec (incl. its descriptive 1-lot outcomes), T1, T2",
    "unchanged_from_v1": "sessions, quotes, fills, nearest expiry, entry times (S1 "
                         f"{S1_ENTRY.strftime('%H:%M')}, S2 {S2_ENTRY.strftime('%H:%M')}), strike choice (S1 ATM, "
                         f"S2 |delta| in {list(S2_DELTA_RANGE)} closest to {S2_DELTA_TARGET}), wings (S1 "
                         f"{S1_WING_STRIKES}, S2 {S2_WING_STRIKES} strike), {MONITOR_SECONDS}-s monitoring, "
                         f"{EXIT_TIME.strftime('%H:%M')} time exit, covered structures only",
    "size": f"exactly {LOTS} lot per trade; no budget gate (no NO_TRADE_RISK); one trade per variant per session",
    "variants": {
        "S1a": f"iron butterfly; a side closes when its short mid >= {1 + S1_LEG_STOP:.2f} x entry mid; position "
               "stop at minus R; R = loss if both sides' stops are hit (each capped at its spread's max loss) + "
               "round-trip charges (the v1 risk per lot)",
        "S1b": "iron butterfly; no per-side stop; ONE stop for the whole position: everything closes when the net "
               "P&L if closed now is at or below minus R; R = the structure's max loss at expiry from the filled "
               "entry + round-trip charges",
        "S2a_CALL": f"call credit spread only (one side); its {S2_LEG_STOP:.0%} stop; position stop at minus R; R as "
                    "S1a for that one side",
        "S2a_PUT": f"put credit spread only (one side); its {S2_LEG_STOP:.0%} stop; position stop at minus R; R as "
                   "S1a for that one side",
        "S2b": f"both spreads as one trade; each side's {S2_LEG_STOP:.0%} stop; position stop at minus R; R as S1a",
    },
    "no_data": "a variant without its legs, the spot or (S2) a recorded short strike in the delta range at entry is "
               "NO_DATA for that session; S2a_CALL / S2a_PUT need only their own side",
    "metrics": "per trade: net rupees and R = net / R (R from that trade's own entry); per variant: sessions, mean / "
               "median / total rupees, mean R, win share, exits, charges, by DTE",
    "judgement": {
        "sample": f"sessions from {EVAL_FIRST_SESSION} with data for the variant; earlier sessions are SEEN and "
                  f"shown separately, never judged",
        "interval": f"mean R, day-block bootstrap (one trade per session, sessions resampled with replacement), "
                    f"{DRAWS:,} draws, seed {SEED}, {CONFIDENCE:.0%} percentile interval (Bonferroni over the "
                    f"{len(VARIANTS)} variants)",
        "INSUFFICIENT": f"fewer than {MIN_SESSIONS} judged sessions",
        "PASS": "the interval lies entirely above 0",
        "FAIL": "the interval lies entirely below 0",
        "UNCLEAR": "otherwise",
        "use": "a PASS only allows a sizing study from T2 and, with owner approval, a PAPER design with its own "
               "pre-registration and /audit-risk; it never enables anything by itself",
    },
    "limits": ["60-second monitoring on 5-second quotes", "fills at the recorded bid / ask assume the size is there",
               "no legging risk", "one market regime per few weeks; VIX 15-18 so far",
               "S2a_CALL / S2a_PUT are each one-directional; their results depend on the period's trend"],
}


def fingerprint(study: dict[str, Any] = STUDY_TBS_V2) -> str:
    """SHA-256 of the canonical JSON of the study design."""
    return hashlib.sha256(json.dumps(study, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


#: the fingerprint recorded in docs/tbs-shadow-v2-preregistration.md
REGISTERED_FINGERPRINT = "5ffa39a4de31e2c4176b51df9e0df0e6d6dc74ea3e4f8462fab85912d1f7b2be"

__all__ = ["CONFIDENCE", "DRAWS", "EVAL_FIRST_SESSION", "FIRST_SESSION", "LOTS", "MIN_SESSIONS",
           "REGISTERED_FINGERPRINT", "REGISTERED_ON", "SEED", "STUDY_TBS_V2", "STUDY_VERSION", "VARIANTS",
           "fingerprint"]
