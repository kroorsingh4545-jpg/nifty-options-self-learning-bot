"""Data quality: IV / spread limits on the core band only, far-OTM wings as warnings, and each
day measured against the option contracts it actually subscribed to (owner 2026-12-19)."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from config.loader import load_config
from research.__main__ import core_band_for, expected_option_contracts, recorded_bands
from research.audit.data_quality import CoreBand, day_quality, render_text, split_core
from research.config import DataQualitySection, RecordingPeriod, load_research_config
from tests.unit.test_research_d1 import DAY, FUT, INDEX, VIX, _rows, bot_db

NEAR, NEXT = date(2026, 11, 24), date(2026, 12, 1)
# bot_db records NIFTY at 24500-24510 (ATM 24500) and two contracts; WCE / WPE are far-OTM wings.
CONTRACTS = {"NSE_FO|1CE": (24500.0, NEAR), "NSE_FO|1PE": (24500.0, NEAR),
             "NSE_FO|WCE": (25500.0, NEAR), "NSE_FO|WPE": (23500.0, NEAR),  # 20 strikes away
             "NSE_FO|XCE": (24700.0, NEXT)}  # next expiry, 4 strikes away
BAND = CoreBand(near_band=5, next_band=3)


def _with_wings(path: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """The two core contracts plus two far-OTM wing contracts sampled just as fully."""
    bot_db(path)
    opts, mkts, sigs = _rows(path)
    wings = [{**r, "instrument_key": r["instrument_key"].replace("|1", "|W")} for r in opts]
    return opts + wings, mkts, sigs


def _quality(opts: list[dict[str, Any]], mkts: list[dict[str, Any]], sigs: list[dict[str, Any]], *,
             expected: int = 4, band: CoreBand | None = BAND) -> dict[str, Any]:
    return day_quality(DAY, opts, mkts, sigs, index_key=INDEX, futures_keys={FUT}, vix_key=VIX,
                       expected_option_contracts=expected, core_band=band, contracts=CONTRACTS)


def _is_wing(r: dict[str, Any]) -> bool:
    return "|W" in str(r["instrument_key"])


def test_far_otm_iv_missing_is_a_warning_only(tmp_path: Path) -> None:
    opts, mkts, sigs = _with_wings(tmp_path / "trading.db")
    for r in opts:
        if _is_wing(r):
            r["iv"] = None  # half of all option rows, every one of them a far-OTM wing
    rep = _quality(opts, mkts, sigs)
    assert rep["clean"], rep["problems"]
    t = rep["totals"]
    assert t["missing_iv_share"] == 0.0 and t["wing_missing_iv_share"] == 1.0
    assert t["core_option_rows"] == t["wing_option_rows"] == len(opts) // 2
    assert any("wing rows (outside the core band): iv missing in 100.0%" in w for w in rep["warnings"])
    assert any("wings (reported only)" in line for line in render_text(rep))


def test_core_band_iv_missing_still_fails(tmp_path: Path) -> None:
    opts, mkts, sigs = _with_wings(tmp_path / "trading.db")
    core = [r for r in opts if not _is_wing(r)]
    for r in core[: len(core) // 50]:  # 2 % of core rows: over the unchanged 1 % limit
        r["iv"] = None
    rep = _quality(opts, mkts, sigs)
    assert not rep["clean"]
    assert any(p.startswith("options (core band): iv missing in 2.0% of rows") for p in rep["problems"])
    # over all rows it would be only 1 %: the wings never dilute a core failure
    assert rep["totals"]["missing_iv_share"] == pytest.approx(0.02, abs=1e-4)


def test_core_abnormal_spreads_fail_and_wing_spreads_warn(tmp_path: Path) -> None:
    opts, mkts, sigs = _with_wings(tmp_path / "trading.db")
    for r in opts:
        if _is_wing(r):
            r.update(bid=1.0, ask=2.0)  # 67 % spread on every wing quote
    rep = _quality(opts, mkts, sigs)
    assert rep["clean"], rep["problems"]
    assert any("abnormal spreads in 100.0%" in w for w in rep["warnings"])
    core = [r for r in opts if not _is_wing(r)]
    for r in core[: len(core) // 50]:
        r.update(bid=50.0, ask=60.0)
    rep = _quality(opts, mkts, sigs)
    assert any(p.startswith("options (core band): abnormal spreads in 2.0%") for p in rep["problems"])


def test_without_a_core_band_every_row_is_checked_as_before(tmp_path: Path) -> None:
    opts, mkts, sigs = _with_wings(tmp_path / "trading.db")
    for r in opts:
        if _is_wing(r):
            r["iv"] = None
    rep = _quality(opts, mkts, sigs, band=None)
    assert not rep["clean"]
    assert "options: iv missing in 50.0% of rows" in rep["problems"]
    assert rep["totals"]["wing_option_rows"] == 0 and rep["warnings"] == []


def test_split_core_follows_the_index_and_keeps_held_and_unknown_rows_core() -> None:
    def row(key: str, at: str, **kw: Any) -> dict[str, Any]:
        return {"instrument_key": key, "received_at": f"2026-11-17T{at}+05:30", **kw}

    index = [row(INDEX, "09:15:00", ltp=24500.0), row(INDEX, "12:00:00", ltp=25480.0)]
    opts = [row("NSE_FO|WCE", "10:00:00"),  # 20 strikes from ATM 24500: wing
            row("NSE_FO|WCE", "12:00:05"),  # ATM is now 25500: core
            row("NSE_FO|WPE", "10:00:00", held=1),  # held: always core
            row("NSE_FO|UNKNOWN", "10:00:00"),  # no strike known: core
            row("NSE_FO|XCE", "10:00:00"),  # next expiry, 4 strikes: wing (next band 3)
            row("NSE_FO|1CE", "09:00:00")]  # before the first index price: placed on it
    core, wings = split_core(DAY, opts, index, CONTRACTS, BAND)
    assert [r["received_at"][11:19] + r["instrument_key"][-3:] for r in wings] == ["10:00:00WCE", "10:00:00XCE"]
    assert len(core) == 4
    assert split_core(DAY, opts, [], CONTRACTS, BAND) == (opts, [])  # no index: nothing escapes the limits


# --------------------------------------------------------------------------- #
# Each day against the contracts it subscribed to
# --------------------------------------------------------------------------- #


def test_an_old_day_is_measured_with_its_own_slot_count(tmp_path: Path) -> None:
    cfg = load_config(use_default_env_file=False)
    hist = load_research_config().data_quality.recording_history
    assert expected_option_contracts(cfg, hist, date(2026, 12, 4)) == 2 * 11 + 2 * 7  # +/- 5 and next +/- 3
    assert expected_option_contracts(cfg, hist, date(2026, 11, 13)) == 2 * 7  # +/- 3, no next expiry
    assert expected_option_contracts(cfg, hist, date(2026, 12, 7)) == 2 * 25 + 2 * 21  # today's settings.yaml
    assert expected_option_contracts(cfg) == 2 * 25 + 2 * 21  # no day: the bot configuration
    # a fully recorded old day is complete against its own 36 contracts, not today's 92
    bot_db(tmp_path / "trading.db")
    opts, mkts, sigs = _rows(tmp_path / "trading.db")
    full = [{**r, "instrument_key": f"{r['instrument_key']}{i}"} for i in range(18) for r in opts]  # 36 contracts
    rep = day_quality(DAY, full, mkts, sigs, index_key=INDEX, futures_keys={FUT}, vix_key=VIX,
                      expected_option_contracts=expected_option_contracts(cfg, hist, date(2026, 12, 4)))
    assert rep["totals"]["option_window_completeness"] == 1.0 and rep["clean"], rep["problems"]
    short = day_quality(DAY, full, mkts, sigs, index_key=INDEX, futures_keys={FUT}, vix_key=VIX,
                        expected_option_contracts=expected_option_contracts(cfg, hist, date(2026, 12, 7)))
    assert short["totals"]["option_window_completeness"] == pytest.approx(36 / 92)  # the old bug: ~39 %


def test_the_core_band_exists_only_on_days_that_recorded_wider() -> None:
    cfg = load_config(use_default_env_file=False)
    q = load_research_config().data_quality
    assert core_band_for(recorded_bands(cfg, q.recording_history, date(2026, 12, 4)), q) is None
    assert core_band_for(recorded_bands(cfg, q.recording_history, date(2026, 11, 13)), q) is None
    band = core_band_for(recorded_bands(cfg, q.recording_history, date(2026, 12, 7)), q)
    assert band == CoreBand(near_band=5, next_band=3, strike_step=50.0)  # the strikes recorded before 7 Dec


def test_recording_history_must_be_in_date_order() -> None:
    p1 = RecordingPeriod(until=date(2026, 12, 6), strike_band=5, next_expiry_band=3)
    p0 = RecordingPeriod(until=date(2026, 11, 15), strike_band=3, next_expiry_band=0)
    assert DataQualitySection(recording_history=(p0, p1)).recording_history == (p0, p1)
    with pytest.raises(ValidationError):
        DataQualitySection(recording_history=(p1, p0))
