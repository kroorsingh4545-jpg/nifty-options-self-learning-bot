"""Study T1 (pricer vs recorded quotes): the pre-registered design cannot change silently."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from research.pricer_check.registration import (
    BAND,
    CHECKPOINTS,
    FIRST_SESSION,
    FIT_LAST_SESSION,
    KEY_DTE,
    LAST_SESSION,
    MONEYNESS,
    REGISTERED_FINGERPRINT,
    REGISTERED_ON,
    STUDY_T1,
    STUDY_VERSION,
    fingerprint,
)

DOC = Path(__file__).resolve().parents[2] / "docs" / "t1-pricer-check-preregistration.md"


def test_the_design_matches_its_registered_fingerprint() -> None:
    assert fingerprint(STUDY_T1) == REGISTERED_FINGERPRINT, (
        "STUDY_T1 changed: register a new version (new STUDY_VERSION, document, fingerprint) instead")


def test_the_registration_document_records_the_same_fingerprint_and_version() -> None:
    text = DOC.read_text(encoding="utf-8")
    assert REGISTERED_FINGERPRINT in text and STUDY_VERSION in text


def test_dates_buckets_and_band() -> None:
    assert date(2026, 12, 5) == REGISTERED_ON
    assert FIRST_SESSION < FIT_LAST_SESSION < LAST_SESSION < REGISTERED_ON
    assert KEY_DTE == ("0", "1") and len(MONEYNESS) == 5 and MONEYNESS[0] == "ATM"
    assert BAND == 0.10 and len(CHECKPOINTS) == 10 and list(CHECKPOINTS) == sorted(CHECKPOINTS)


def test_any_change_changes_the_fingerprint() -> None:
    assert fingerprint({**STUDY_T1, "version": "t1.v2"}) != REGISTERED_FINGERPRINT
