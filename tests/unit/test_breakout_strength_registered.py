"""Study S8 (weak vs strong ORB breakouts): the pre-registered design cannot change silently."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from research.breakout_strength.registration import (
    FORWARD_FROM,
    QUANTILES,
    REGISTERED_FINGERPRINT,
    REGISTERED_ON,
    STUDY_S8,
    STUDY_VERSION,
    TEST_YEARS,
    TRAIN_YEARS,
    fingerprint,
)

DOC = Path(__file__).resolve().parents[2] / "docs" / "s8-breakout-strength-preregistration.md"


def test_the_design_matches_its_registered_fingerprint() -> None:
    assert fingerprint(STUDY_S8) == REGISTERED_FINGERPRINT, (
        "STUDY_S8 changed: register a new version (new STUDY_VERSION, document, fingerprint) instead")


def test_the_registration_document_records_the_same_fingerprint_and_version() -> None:
    text = DOC.read_text(encoding="utf-8")
    assert REGISTERED_FINGERPRINT in text and STUDY_VERSION in text


def test_dates_split_candidates_and_primary_metric() -> None:
    assert date(2026, 12, 5) == REGISTERED_ON and FORWARD_FROM > REGISTERED_ON
    assert TRAIN_YEARS == (2022, 2023, 2024) and TEST_YEARS == (2025, 2026)
    assert len(QUANTILES) == 4 and max(QUANTILES) <= 0.5
    assert "KEPT" in STUDY_S8["primary_metric"] and "not the total" in STUDY_S8["primary_metric"]


def test_any_change_changes_the_fingerprint() -> None:
    assert fingerprint({**STUDY_S8, "version": "s8.v2"}) != REGISTERED_FINGERPRINT
