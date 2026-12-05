"""TBS shadow tbs.v3: the pre-registered design cannot change silently, and it differs from tbs.v2 only in S1b."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from research.tbs_shadow.registration_v2 import EVAL_FIRST_SESSION as V2_EVAL_FIRST
from research.tbs_shadow.registration_v2 import REGISTERED_FINGERPRINT as V2_FINGERPRINT
from research.tbs_shadow.registration_v2 import STUDY_TBS_V2
from research.tbs_shadow.registration_v2 import VARIANTS as V2_VARIANTS
from research.tbs_shadow.registration_v2 import fingerprint as v2_fingerprint
from research.tbs_shadow.registration_v3 import (
    EVAL_FIRST_SESSION,
    REGISTERED_FINGERPRINT,
    REGISTERED_ON,
    STUDY_TBS_V3,
    STUDY_VERSION,
    VARIANTS,
    fingerprint,
)

DOC = Path(__file__).resolve().parents[2] / "docs" / "tbs-shadow-v3-preregistration.md"


def test_the_design_matches_its_registered_fingerprint() -> None:
    assert fingerprint(STUDY_TBS_V3) == REGISTERED_FINGERPRINT, (
        "STUDY_TBS_V3 changed: register a new version (new STUDY_VERSION, document, fingerprint) instead")


def test_v2_is_still_registered_unchanged() -> None:
    assert v2_fingerprint() == V2_FINGERPRINT


def test_the_registration_document_records_the_same_fingerprint_and_version() -> None:
    text = DOC.read_text(encoding="utf-8")
    assert REGISTERED_FINGERPRINT in text and STUDY_VERSION in text


def test_only_s1b_changes_and_the_count_starts_on_7_december() -> None:
    assert date(2026, 12, 5) == REGISTERED_ON < EVAL_FIRST_SESSION == V2_EVAL_FIRST == date(2026, 12, 7)
    assert {k: v for k, v in VARIANTS.items() if k != "S1b"} == {k: v for k, v in V2_VARIANTS.items() if k != "S1b"}
    assert VARIANTS["S1b"] == ("S1", "BOTH", None, "MAX_LOSS_PRICE")
    changed = {k for k in set(STUDY_TBS_V2) | set(STUDY_TBS_V3) if STUDY_TBS_V2.get(k) != STUDY_TBS_V3.get(k)}
    assert changed == {"version", "based_on", "change", "already_seen", "variants"}
    assert [k for k in STUDY_TBS_V3["variants"] if STUDY_TBS_V3["variants"][k] != STUDY_TBS_V2["variants"][k]] == [
        "S1b"]
    assert STUDY_TBS_V3["judgement"] == STUDY_TBS_V2["judgement"]


def test_any_change_changes_the_fingerprint() -> None:
    assert fingerprint({**STUDY_TBS_V3, "version": "tbs.v4"}) != REGISTERED_FINGERPRINT
