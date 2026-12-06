"""Pre-registered design tbs.v4 of the TBS shadow simulators: tbs.v3 plus ONE new variant, S1c.

Fixed on 2026-12-06 by owner decision, BEFORE any v4 run (S1c has never been simulated) and before the first judged
session (7 Dec 2026).
S1c = S1's 09:20 iron butterfly (the same ATM shorts) with each protective wing at the recorded strike nearest
0.15 |delta| instead of 2 strikes out, and tbs.v3's S1b stop (price loss on mids at the structure's max loss; costs
added to the result afterwards). If a side's 0.15-delta strike is not inside the recorded band, the session is
NO_DATA ("no data") for S1c. The five tbs.v3 variants are unchanged. The judgement is tbs.v3's, its Bonferroni
correction counted over the six variants (0.05 / 6).
tbs.v1, tbs.v2 and tbs.v3 stay registered and unchanged. The fingerprint of ``STUDY_TBS_V4`` is in
``docs/tbs-shadow-v4-preregistration.md`` and checked by ``tests/unit/test_tbs_shadow_v4_registered.py``.
Shadow only: nothing here sizes, places or simulates an order in the bot.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from typing import Any

from research.tbs_shadow.registration import OPTION_QUOTE_MAX_AGE_S
from research.tbs_shadow.registration_v2 import DRAWS, MIN_SESSIONS, SEED
from research.tbs_shadow.registration_v3 import REGISTERED_FINGERPRINT as V3_FINGERPRINT
from research.tbs_shadow.registration_v3 import STUDY_TBS_V3
from research.tbs_shadow.registration_v3 import VARIANTS as V3_VARIANTS

STUDY_VERSION = "tbs.v4"
REGISTERED_ON = date(2026, 12, 6)
#: unchanged from tbs.v2 / tbs.v3: the first judged session
EVAL_FIRST_SESSION = date(2026, 12, 7)
#: S1c's wings: the recorded strike whose |delta| at entry is nearest this
S1C_WING_DELTA = 0.15

#: tbs.v3's variants plus S1c ("WING_DELTA": S1's shorts, wings by recorded delta)
VARIANTS: dict[str, tuple[str, str, float | None, str]] = {
    **V3_VARIANTS, "S1c": ("S1", "WING_DELTA", None, "MAX_LOSS_PRICE")}
#: Bonferroni over the six variants: 0.05 / 6 two-sided
CONFIDENCE = 1 - 0.05 / len(VARIANTS)

S1C = (f"iron butterfly at S1's entry with S1's ATM short call and short put; each protective wing at the recorded "
       f"strike nearest {S1C_WING_DELTA} |delta|: for the call wing, among the recorded calls ABOVE the ATM strike "
       f"with a fresh quote at entry (at most {OPTION_QUOTE_MAX_AGE_S} s old, usable mid) that carries a recorded "
       f"delta, the strike whose |delta| is closest to {S1C_WING_DELTA} (tie: the further OTM); the put wing the "
       f"same among the recorded puts BELOW the ATM strike. The {S1C_WING_DELTA}-delta strike is in the recorded "
       f"band only if that side's recorded deltas bracket it (at least one |delta| >= {S1C_WING_DELTA} and one "
       f"<= {S1C_WING_DELTA}); otherwise the session is NO_DATA for S1c, logged 'no data'. Stop and R exactly as "
       f"tbs.v3 S1b: no per-side stop; everything closes at the first monitoring time the PRICE loss on mids "
       f"reaches the structure's max loss at expiry from the entry mids x lot; spreads, slippage and charges are "
       f"added to the result afterwards; R = the max loss at expiry from the filled entry + round-trip charges")

STUDY_TBS_V4: dict[str, Any] = {
    **STUDY_TBS_V3,
    "version": STUDY_VERSION,
    "based_on": f"tbs.v3 (fingerprint {V3_FINGERPRINT}); its five variants unchanged; one variant added (S1c)",
    "change": f"new variant S1c: S1's iron butterfly with each wing at the recorded strike nearest "
              f"{S1C_WING_DELTA} |delta| and tbs.v3's S1b stop; the Bonferroni correction counts six variants",
    "already_seen": "tbs.v1, tbs.v2 and tbs.v3 on 16 Nov - 4 Dec (incl. S1b's stops on 50-point flies), T1, T2; "
                    "S1c never run; no session from 7 Dec",
    "variants": {**STUDY_TBS_V3["variants"], "S1c": S1C},
    "no_data": STUDY_TBS_V3["no_data"] + f"; S1c also when a side's {S1C_WING_DELTA}-delta wing is not inside the "
                                         "recorded band (logged 'no data')",
    "judgement": {
        **STUDY_TBS_V3["judgement"],
        "interval": f"mean R, day-block bootstrap (one trade per session, sessions resampled with replacement), "
                    f"{DRAWS:,} draws, seed {SEED}, {CONFIDENCE:.4%} percentile interval (Bonferroni over the "
                    f"{len(VARIANTS)} variants: 0.05 / {len(VARIANTS)} two-sided)",
        "INSUFFICIENT": f"fewer than {MIN_SESSIONS} judged sessions",
    },
}


def fingerprint(study: dict[str, Any] = STUDY_TBS_V4) -> str:
    """SHA-256 of the canonical JSON of the study design."""
    return hashlib.sha256(json.dumps(study, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


#: the fingerprint recorded in docs/tbs-shadow-v4-preregistration.md
REGISTERED_FINGERPRINT = "9091961c392b7e39f0baf4141e457a13b0c3f91292261de7f6a56fcea3673f13"

__all__ = ["CONFIDENCE", "EVAL_FIRST_SESSION", "REGISTERED_FINGERPRINT", "REGISTERED_ON", "S1C", "S1C_WING_DELTA",
           "STUDY_TBS_V4", "STUDY_VERSION", "VARIANTS", "fingerprint"]
