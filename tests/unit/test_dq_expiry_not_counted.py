"""Data quality on NIFTY weekly expiry days (owner 2026-12-19): checked and reported in full,
marked "EXPIRY - not counted", and never breaking or adding to the clean-session streak."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

from config.loader import load_config
from research.__main__ import nifty_expiry_days
from research.audit.data_quality import consecutive_clean, day_quality, render_text
from research.config import load_research_config
from research.store import ResearchStore
from tests.unit.test_research_d1 import DAY, FUT, INDEX, VIX, _rows, bot_db, store  # noqa: F401 (fixture)


def rep(day: str, clean: bool, expiry: bool = False) -> dict[str, Any]:
    return {"day": day, "clean": clean, "expiry_day": expiry, "counted": not expiry}


def test_a_failing_expiry_day_leaves_the_streak_unchanged() -> None:
    days = [rep("2026-12-14", True), rep("2026-12-16", True)]
    assert consecutive_clean(days) == 2
    assert consecutive_clean([*days, rep("2026-12-15", False, expiry=True)]) == 2  # in between: not broken
    assert consecutive_clean([*days, rep("2026-12-17", False, expiry=True)]) == 2  # most recent: not broken


def test_a_clean_expiry_day_leaves_the_streak_unchanged() -> None:
    days = [rep("2026-12-14", True), rep("2026-12-16", True)]
    assert consecutive_clean([*days, rep("2026-12-15", True, expiry=True)]) == 2  # does not add
    assert consecutive_clean([rep("2026-12-15", True, expiry=True)]) == 0


def test_a_failing_normal_day_still_resets_the_streak() -> None:
    days = [rep("2026-12-10", True), rep("2026-12-11", True), rep("2026-12-14", False)]
    assert consecutive_clean(days) == 0
    assert consecutive_clean([*days, rep("2026-12-15", True, expiry=True), rep("2026-12-16", True)]) == 1
    # an old report without the new fields counts, exactly as before
    assert consecutive_clean([{"day": "2026-12-16", "clean": False}, {"day": "2026-12-17", "clean": True}]) == 1


def test_an_expiry_day_is_still_checked_with_the_same_limits(tmp_path: Path) -> None:
    bot_db(tmp_path / "trading.db")
    opts, mkts, sigs = _rows(tmp_path / "trading.db")
    for r in opts[: len(opts) // 50]:
        r["iv"] = None  # 2 % missing: over the unchanged 1 % limit
    kw: dict[str, Any] = {"index_key": INDEX, "futures_keys": {FUT}, "vix_key": VIX, "expected_option_contracts": 2}
    normal = day_quality(DAY, opts, mkts, sigs, **kw)
    expiry = day_quality(DAY, opts, mkts, sigs, expiry_day=True, **kw)
    assert expiry["problems"] == normal["problems"] and not expiry["clean"]
    assert expiry["expiry_day"] and not expiry["counted"] and normal["counted"] and not normal["expiry_day"]
    assert "EXPIRY - not counted (PROBLEMS)" in render_text(expiry)[0]
    assert "EXPIRY" not in render_text(normal)[0]


def test_expiry_days_come_from_the_stored_calendar_without_upstox(store: ResearchStore) -> None:  # noqa: F811
    cfg, rcfg = load_config(use_default_env_file=False), load_research_config()
    got = nifty_expiry_days(cfg, rcfg, store, date(2026, 11, 18), date(2026, 12, 18))
    # Tuesdays; Tue 24 Nov 2026 is a configured NSE holiday, so that expiry is Mon 23 Nov
    assert sorted(got) == [date(2026, 11, 23), date(2026, 12, 1), date(2026, 12, 8), date(2026, 12, 15)]
