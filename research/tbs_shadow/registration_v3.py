"""Pre-registered design tbs.v3 of the TBS shadow simulators: tbs.v2 with ONE change, S1b's stop.

Fixed on 2026-12-05 by owner decision, BEFORE any v3 run and before the first judged session (7 Dec 2026).
Why: in tbs.v2, S1b's position stop ("net P&L if closed now <= -R") counted the round-trip cost of four legs,
about one R for a 50-point iron butterfly, so it fired within minutes on costs (docs/tbs-shadow-v2-findings.md).
The change: S1b's stop counts the PRICE loss only (the structure's mid prices against its entry mids); spreads,
slippage and charges are added to the result afterwards, never to the stop. Everything else is tbs.v2 exactly:
the other four variants, fills, R, the judgement and its first session.
tbs.v1 and tbs.v2 stay registered and unchanged. The fingerprint of ``STUDY_TBS_V3`` is in
``docs/tbs-shadow-v3-preregistration.md`` and checked by ``tests/unit/test_tbs_shadow_v3_registered.py``.
Shadow only: nothing here sizes, places or simulates an order in the bot.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from typing import Any

from research.tbs_shadow.registration_v2 import REGISTERED_FINGERPRINT as V2_FINGERPRINT
from research.tbs_shadow.registration_v2 import STUDY_TBS_V2
from research.tbs_shadow.registration_v2 import VARIANTS as V2_VARIANTS

STUDY_VERSION = "tbs.v3"
REGISTERED_ON = date(2026, 12, 5)
#: unchanged from tbs.v2: the first judged session
EVAL_FIRST_SESSION = date(2026, 12, 7)

#: tbs.v2's variants with S1b's position stop on the price loss
VARIANTS: dict[str, tuple[str, str, float | None, str]] = {**V2_VARIANTS, "S1b": ("S1", "BOTH", None, "MAX_LOSS_PRICE")}

S1B_V3 = ("iron butterfly; no per-side stop; ONE stop for the whole position: everything closes at the first "
          "monitoring time the PRICE loss reaches the structure's max loss, both measured on mid prices: the price "
          "loss = (entry mids of the short legs - their current mids + current mids of the wings - their entry "
          "mids) x lot, needing a usable mid on all four legs that minute; the threshold = the max loss at expiry "
          "from the entry mids (research.multileg.max_loss_per_unit) x lot. No spread, slippage or charge is in "
          "the stop; the exit is then filled at the recorded bid / ask + slippage and every charge is added to the "
          "result. R unchanged from tbs.v2 (max loss from the filled entry + round-trip charges)")

STUDY_TBS_V3: dict[str, Any] = {
    **STUDY_TBS_V2,
    "version": STUDY_VERSION,
    "based_on": f"tbs.v2 (fingerprint {V2_FINGERPRINT}), unchanged except variants.S1b",
    "change": "S1b's position stop counts the price loss only (mids); costs are added to the result afterwards",
    "already_seen": "tbs.v1 and tbs.v2 on 16 Nov - 4 Dec (incl. S1b's cost-driven stops), T1, T2; no session "
                    "from 7 Dec",
    "variants": {**STUDY_TBS_V2["variants"], "S1b": S1B_V3},
}


def fingerprint(study: dict[str, Any] = STUDY_TBS_V3) -> str:
    """SHA-256 of the canonical JSON of the study design."""
    return hashlib.sha256(json.dumps(study, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


#: the fingerprint recorded in docs/tbs-shadow-v3-preregistration.md
REGISTERED_FINGERPRINT = "71652ff22af14bd203f204ae2300e905c5a54c4051534061775e2c803ee6983d"

__all__ = ["EVAL_FIRST_SESSION", "REGISTERED_FINGERPRINT", "REGISTERED_ON", "S1B_V3", "STUDY_TBS_V3",
           "STUDY_VERSION", "VARIANTS", "fingerprint"]
