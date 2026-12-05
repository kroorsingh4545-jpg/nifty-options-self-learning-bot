"""Study T2 (Monte Carlo drawdowns): the pre-registered design cannot change silently."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from config import hard_limits
from research.montecarlo.registration import (
    EXPECTANCIES_R,
    GLOBAL_DAILY_CAP,
    REGISTERED_FINGERPRINT,
    REGISTERED_ON,
    RISK_PER_TRADE,
    SHAPES,
    STRATEGY_CAPITAL,
    STRATEGY_DAILY_CAP,
    STUDY_T2,
    STUDY_VERSION,
    fingerprint,
)

DOC = Path(__file__).resolve().parents[2] / "docs" / "t2-montecarlo-preregistration.md"


def test_the_design_matches_its_registered_fingerprint() -> None:
    assert fingerprint(STUDY_T2) == REGISTERED_FINGERPRINT, (
        "STUDY_T2 changed: register a new version (new STUDY_VERSION, document, fingerprint) instead")


def test_the_registration_document_records_the_same_fingerprint_and_version() -> None:
    text = DOC.read_text(encoding="utf-8")
    assert REGISTERED_FINGERPRINT in text and STUDY_VERSION in text


def test_shapes_are_valid_probability_splits() -> None:
    assert date(2026, 12, 5) == REGISTERED_ON and 0.0 in EXPECTANCIES_R
    for p, tau, x in SHAPES.values():
        assert 0 < p < 1 and 0 < tau < 1 and p + tau < 1 and -1 < x < 0
        for e in EXPECTANCIES_R:
            assert (e + tau - (1 - p - tau) * x) / p > 0  # the solved win size is positive


def test_the_study_never_goes_beyond_the_hard_limits() -> None:
    assert max(RISK_PER_TRADE) <= hard_limits.MAX_RISK_PER_TRADE_RS_PAPER
    assert STRATEGY_DAILY_CAP == hard_limits.MAX_DAILY_LOSS_PER_STRATEGY_RS
    assert GLOBAL_DAILY_CAP == hard_limits.MAX_GLOBAL_DAILY_LOSS_RS
    assert STRATEGY_CAPITAL == hard_limits.PER_STRATEGY_CAPITAL


def test_any_change_changes_the_fingerprint() -> None:
    assert fingerprint({**STUDY_T2, "version": "t2.v2"}) != REGISTERED_FINGERPRINT
