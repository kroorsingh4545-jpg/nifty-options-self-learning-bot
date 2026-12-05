"""TBS shadow tbs.v2: the pre-registered design cannot change silently."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from research.tbs_shadow.registration import REGISTERED_FINGERPRINT as V1_FINGERPRINT
from research.tbs_shadow.registration import fingerprint as v1_fingerprint
from research.tbs_shadow.registration_v2 import (
    CONFIDENCE,
    EVAL_FIRST_SESSION,
    LOTS,
    MIN_SESSIONS,
    REGISTERED_FINGERPRINT,
    REGISTERED_ON,
    STUDY_TBS_V2,
    STUDY_VERSION,
    VARIANTS,
    fingerprint,
)

DOC = Path(__file__).resolve().parents[2] / "docs" / "tbs-shadow-v2-preregistration.md"


def test_the_design_matches_its_registered_fingerprint() -> None:
    assert fingerprint(STUDY_TBS_V2) == REGISTERED_FINGERPRINT, (
        "STUDY_TBS_V2 changed: register a new version (new STUDY_VERSION, document, fingerprint) instead")


def test_v1_is_still_registered_unchanged() -> None:
    assert v1_fingerprint() == V1_FINGERPRINT


def test_the_registration_document_records_the_same_fingerprint_and_version() -> None:
    text = DOC.read_text(encoding="utf-8")
    assert REGISTERED_FINGERPRINT in text and STUDY_VERSION in text


def test_the_owner_choices() -> None:
    assert date(2026, 12, 5) == REGISTERED_ON < EVAL_FIRST_SESSION  # judged only on unseen sessions
    assert LOTS == 1 and MIN_SESSIONS == 40 and CONFIDENCE == 0.99
    assert set(VARIANTS) == {"S1a", "S1b", "S2a_CALL", "S2a_PUT", "S2b"}
    assert VARIANTS["S1a"][2] == 0.20 and VARIANTS["S1b"][2] is None and VARIANTS["S1b"][3] == "MAX_LOSS"
    assert all(VARIANTS[k][2] == 0.50 and VARIANTS[k][3] == "RISK" for k in ("S2a_CALL", "S2a_PUT", "S2b"))


def test_any_change_changes_the_fingerprint() -> None:
    assert fingerprint({**STUDY_TBS_V2, "version": "tbs.v3"}) != REGISTERED_FINGERPRINT
