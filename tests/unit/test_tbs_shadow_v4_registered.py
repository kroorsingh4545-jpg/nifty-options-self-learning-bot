"""TBS shadow tbs.v4: the pre-registered design cannot change silently, and it only adds S1c to tbs.v3."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from research.tbs_shadow.registration_v3 import EVAL_FIRST_SESSION as V3_EVAL_FIRST
from research.tbs_shadow.registration_v3 import REGISTERED_FINGERPRINT as V3_FINGERPRINT
from research.tbs_shadow.registration_v3 import STUDY_TBS_V3
from research.tbs_shadow.registration_v3 import VARIANTS as V3_VARIANTS
from research.tbs_shadow.registration_v3 import fingerprint as v3_fingerprint
from research.tbs_shadow.registration_v4 import (
    CONFIDENCE,
    EVAL_FIRST_SESSION,
    REGISTERED_FINGERPRINT,
    REGISTERED_ON,
    S1C_WING_DELTA,
    STUDY_TBS_V4,
    STUDY_VERSION,
    VARIANTS,
    fingerprint,
)

DOC = Path(__file__).resolve().parents[2] / "docs" / "tbs-shadow-v4-preregistration.md"


def test_the_design_matches_its_registered_fingerprint() -> None:
    assert fingerprint(STUDY_TBS_V4) == REGISTERED_FINGERPRINT, (
        "STUDY_TBS_V4 changed: register a new version (new STUDY_VERSION, document, fingerprint) instead")


def test_v3_is_still_registered_unchanged() -> None:
    assert v3_fingerprint() == V3_FINGERPRINT


def test_the_registration_document_records_the_same_fingerprint_and_version() -> None:
    text = DOC.read_text(encoding="utf-8")
    assert REGISTERED_FINGERPRINT in text and STUDY_VERSION in text


def test_only_s1c_is_added_and_the_count_starts_on_7_december() -> None:
    assert date(2026, 12, 6) == REGISTERED_ON < EVAL_FIRST_SESSION == V3_EVAL_FIRST == date(2026, 12, 7)
    assert {k: v for k, v in VARIANTS.items() if k != "S1c"} == V3_VARIANTS
    assert VARIANTS["S1c"] == ("S1", "WING_DELTA", None, "MAX_LOSS_PRICE")
    assert len(VARIANTS) == 6 and S1C_WING_DELTA == 0.15
    changed = {k for k in set(STUDY_TBS_V3) | set(STUDY_TBS_V4) if STUDY_TBS_V3.get(k) != STUDY_TBS_V4.get(k)}
    assert changed == {"version", "based_on", "change", "already_seen", "variants", "no_data", "judgement"}
    assert {k: v for k, v in STUDY_TBS_V4["variants"].items() if k != "S1c"} == STUDY_TBS_V3["variants"]
    jv3, jv4 = STUDY_TBS_V3["judgement"], STUDY_TBS_V4["judgement"]
    assert {k for k in jv3 | jv4 if jv3.get(k) != jv4.get(k)} == {"interval"}  # 6 variants in the Bonferroni count


def test_bonferroni_over_six_variants() -> None:
    assert abs(CONFIDENCE - (1 - 0.05 / 6)) < 1e-12
    assert "0.05 / 6" in STUDY_TBS_V4["judgement"]["interval"]


def test_any_change_changes_the_fingerprint() -> None:
    assert fingerprint({**STUDY_TBS_V4, "version": "tbs.v5"}) != REGISTERED_FINGERPRINT
