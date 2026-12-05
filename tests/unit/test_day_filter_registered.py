"""Study S7 (no-trade day filter): the pre-registered design cannot change silently."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from research.day_filter.registration import (
    CONDITIONS,
    FORWARD_FROM,
    REGISTERED_FINGERPRINT,
    REGISTERED_ON,
    STRATEGIES,
    STUDY_S7,
    STUDY_VERSION,
    TEST_YEARS,
    TRAIN_YEARS,
    fingerprint,
)

DOC = Path(__file__).resolve().parents[2] / "docs" / "s7-day-filter-preregistration.md"


def test_the_design_matches_its_registered_fingerprint() -> None:
    assert fingerprint(STUDY_S7) == REGISTERED_FINGERPRINT, (
        "STUDY_S7 changed: register a new version (new STUDY_VERSION, document, fingerprint) instead")


def test_the_registration_document_records_the_same_fingerprint_and_version() -> None:
    text = DOC.read_text(encoding="utf-8")
    assert REGISTERED_FINGERPRINT in text and STUDY_VERSION in text


def test_registration_dates_split_and_scope() -> None:
    assert date(2026, 12, 5) == REGISTERED_ON and FORWARD_FROM > REGISTERED_ON
    assert TRAIN_YEARS == (2022, 2023, 2024) and TEST_YEARS == (2025, 2026)
    assert not set(TRAIN_YEARS) & set(TEST_YEARS)
    assert STUDY_S7["data"]["lot_size"] == 65
    assert "close-checked" in STUDY_S7["expected_move"] and "_nifty_daily" in STUDY_S7["data"]["daily_closes"]


def test_the_filter_can_only_say_no() -> None:
    assert "never" in STUDY_S7["filter"] and "SAY NO" in STUDY_S7["goal"]


def test_candidate_count_matches_the_conditions() -> None:
    per_strategy = sum(len(buckets) for _, buckets in CONDITIONS.values())
    assert per_strategy == 18 and len(STRATEGIES) * per_strategy == 36
    assert "36 candidates" in STUDY_S7["filter"]["candidates"]


def test_any_change_changes_the_fingerprint() -> None:
    assert fingerprint({**STUDY_S7, "version": "s7.v2"}) != REGISTERED_FINGERPRINT
