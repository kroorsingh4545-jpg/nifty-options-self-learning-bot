"""TBS shadow simulators: the pre-registered design cannot change silently."""

from __future__ import annotations

from datetime import date, time
from pathlib import Path

from research.tbs_shadow.registration import (
    EXIT_TIME,
    MAX_LOSS_PER_TRADE,
    REGISTERED_FINGERPRINT,
    REGISTERED_ON,
    RISK_PER_TRADE,
    S1_ENTRY,
    S1_LEG_STOP,
    S2_DELTA_RANGE,
    S2_ENTRY,
    S2_LEG_STOP,
    STUDY_TBS,
    STUDY_VERSION,
    TRADES_PER_DAY,
    fingerprint,
)

DOC = Path(__file__).resolve().parents[2] / "docs" / "tbs-shadow-preregistration.md"


def test_the_design_matches_its_registered_fingerprint() -> None:
    assert fingerprint(STUDY_TBS) == REGISTERED_FINGERPRINT, (
        "STUDY_TBS changed: register a new version (new STUDY_VERSION, document, fingerprint) instead")


def test_the_registration_document_records_the_same_fingerprint_and_version() -> None:
    text = DOC.read_text(encoding="utf-8")
    assert REGISTERED_FINGERPRINT in text and STUDY_VERSION in text


def test_the_owner_numbers() -> None:
    assert date(2026, 12, 5) == REGISTERED_ON
    assert RISK_PER_TRADE == 1_000.0 and TRADES_PER_DAY == 1
    assert MAX_LOSS_PER_TRADE == 5_000.0  # never above the per-strategy daily loss cap
    assert time(9, 20) == S1_ENTRY and time(13, 30) == S2_ENTRY
    assert time(15, 10) > EXIT_TIME  # before the bot's square-off window
    assert S1_LEG_STOP == 0.20 and S2_LEG_STOP == 0.50 and S2_DELTA_RANGE == (0.10, 0.20)


def test_any_change_changes_the_fingerprint() -> None:
    assert fingerprint({**STUDY_TBS, "version": "tbs.v2"}) != REGISTERED_FINGERPRINT
