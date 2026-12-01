"""Study S1 (VWAP + EMA on history): the pre-registered design cannot change silently."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from research.vwap_study.exits import H2_EXITS, H6_EXITS
from research.vwap_study.registration import (
    FORWARD_FROM,
    REGISTERED_FINGERPRINT,
    REGISTERED_ON,
    STUDY_S1,
    STUDY_S1_V1,
    STUDY_VERSION,
    V1_FINGERPRINT,
    fingerprint,
)

DOC = Path(__file__).resolve().parents[2] / "docs" / "s1-vwap-preregistration.md"


def test_the_design_matches_its_registered_fingerprint() -> None:
    assert fingerprint(STUDY_S1) == REGISTERED_FINGERPRINT, (
        "STUDY_S1 changed: register a new version (new STUDY_VERSION, document, fingerprint) instead")


def test_the_registration_document_records_the_same_fingerprint_and_version() -> None:
    text = DOC.read_text(encoding="utf-8")
    assert REGISTERED_FINGERPRINT in text and STUDY_VERSION in text


def test_registration_dates_and_scope() -> None:
    assert date(2026, 12, 1) == REGISTERED_ON and FORWARD_FROM > REGISTERED_ON
    assert STUDY_S1["data"]["years_tested"] == [2022, 2023, 2024, 2025]
    assert set(STUDY_S1["hypotheses"]) == {f"H{i}" for i in range(1, 7)}
    assert STUDY_S1["data"]["lot_size"] == 65
    assert "PROXY" in STUDY_S1["proxy"]["label"] and "ESTIMATE" in STUDY_S1["option_estimates"]["label"]


def test_v1_is_kept_unchanged_and_v2_changes_only_h6_trail40() -> None:
    assert fingerprint(STUDY_S1_V1) == V1_FINGERPRINT and V1_FINGERPRINT in DOC.read_text(encoding="utf-8")
    assert STUDY_VERSION == "s1.v2" and STUDY_S1_V1["version"] == "s1.v1"
    changed = {k for k in STUDY_S1 if STUDY_S1.get(k) != STUDY_S1_V1.get(k)}
    assert changed == {"version", "hypotheses", "amendment_v2"}
    assert {h for h in STUDY_S1["hypotheses"] if STUDY_S1["hypotheses"][h] != STUDY_S1_V1["hypotheses"][h]} == {"H6"}
    assert "NO fixed target" in STUDY_S1["hypotheses"]["H6"]


def test_coded_trail40_has_no_target_and_differs_from_t2r() -> None:
    trail40 = next(s for s in H6_EXITS if s.name == "TRAIL40")
    t2r = next(s for s in H2_EXITS if s.name == "T2R")
    assert trail40.no_target and trail40 != t2r


def test_any_change_changes_the_fingerprint() -> None:
    assert fingerprint({**STUDY_S1, "version": "s1.v3"}) != REGISTERED_FINGERPRINT
