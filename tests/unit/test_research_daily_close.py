"""Daily-close check: a NIFTY daily close far from the day's last 1-minute close
is flagged and never used by forecasts or outcomes (synthetic candles; the
30 Nov 2026 numbers are the test case)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, datetime, time, timedelta
from pathlib import Path

import pytest

from core.clock import IST
from core.models import Candle
from research.audit.daily_close import flagged_daily_closes
from research.config import load_research_config
from research.forecast.panel import load_panel
from research.forecast.run import run_build
from research.store import ResearchStore
from tests.unit.test_research_forecast import _fill_store, weekdays

RCFG = load_research_config()
FC = RCFG.forecast
NIFTY, VIX = RCFG.instruments.nifty_index_key, RCFG.instruments.india_vix_key
AT = datetime(2026, 11, 30, 19, 0, tzinfo=IST)
NOV30 = date(2026, 11, 30)
BAD, LAST_MINUTE = 26150.55, 25971.55  # Upstox daily close vs the index's last traded value that day


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ResearchStore]:
    s = ResearchStore.open(tmp_path / "research.db")
    yield s
    s.close()


def daily(day: date, o: float, h: float, lo: float, c: float, key: str = NIFTY) -> Candle:
    start = datetime.combine(day, time(0), tzinfo=IST)
    return Candle(instrument_key=key, timeframe_minutes=1440, start=start, end=start + timedelta(days=1),
                  open=o, high=h, low=lo, close=c)


def minutes(day: date, last_close: float, *, until: time = time(15, 29), base: float | None = None) -> list[Candle]:
    """1-minute candles from 09:15 to ``until`` (inclusive); the last one closes at ``last_close``."""
    t = datetime.combine(day, time(9, 15), tzinfo=IST)
    end = datetime.combine(day, until, tzinfo=IST)
    out, px = [], base if base is not None else last_close
    while t <= end:
        c = last_close if t == end else px + (1.0 if t.minute % 2 else -1.0)
        out.append(Candle(instrument_key=NIFTY, timeframe_minutes=1, start=t, end=t + timedelta(minutes=1),
                          open=px, high=max(px, c) + 0.5, low=min(px, c) - 0.5, close=c))
        px, t = c, t + timedelta(minutes=1)
    return out


def test_the_30_november_close_is_flagged_and_a_normal_close_is_not(store: ResearchStore) -> None:
    store.upsert_daily([daily(date(2026, 11, 27), 25800.0, 25850.0, 25560.0, 25607.2),
                        daily(NOV30, 25700.0, 26160.0, 25690.0, BAD)], at=AT)
    store.upsert_minutes(minutes(date(2026, 11, 27), 25593.85) + minutes(NOV30, LAST_MINUTE), at=AT)
    flags = flagged_daily_closes(store, NIFTY, max_diff_pct=FC.max_close_diff_pct,
                                 last_minute=FC.close_check_last_minute)
    assert list(flags) == [NOV30]  # 27 Nov: 25,607.20 vs 25,593.85 = +0.05 %, a normal closing auction
    f = flags[NOV30]
    assert (f.daily_close, f.minute_close, f.minute_start.time()) == (BAD, LAST_MINUTE, time(15, 29))
    assert f.diff_pct == pytest.approx(0.689, abs=0.001)
    assert "26,150.55" in f.line() and "25,971.55" in f.line() and "never used" in f.line()


def test_days_without_full_minute_history_are_not_checked(store: ResearchStore) -> None:
    store.upsert_daily([daily(date(2026, 11, 26), 25800.0, 26200.0, 25700.0, 26150.0),
                        daily(date(2026, 11, 27), 25800.0, 26200.0, 25700.0, 26150.0)], at=AT)
    store.upsert_minutes(minutes(date(2026, 11, 26), 25900.0, until=time(14, 0)), at=AT)  # ends too early
    assert flagged_daily_closes(store, NIFTY, max_diff_pct=0.25, last_minute=time(15, 25)) == {}


def test_a_difference_at_the_limit_is_not_flagged(store: ResearchStore) -> None:
    store.upsert_daily([daily(NOV30, 25900.0, 26100.0, 25900.0, 26060.0)], at=AT)  # +0.247 % vs 25,995.75
    store.upsert_minutes(minutes(NOV30, 25995.75), at=AT)
    assert flagged_daily_closes(store, NIFTY, max_diff_pct=0.25, last_minute=time(15, 25)) == {}


def test_the_panel_never_uses_a_flagged_close(store: ResearchStore) -> None:
    store.upsert_daily([daily(NOV30, 26100.0, 26160.0, 26050.0, BAD), daily(NOV30, 16.0, 16.0, 16.0, 16.0, VIX)],
                       at=AT)
    store.upsert_minutes(minutes(NOV30, LAST_MINUTE, base=26080.0), at=AT)
    flags = flagged_daily_closes(store, NIFTY, max_diff_pct=0.25, last_minute=time(15, 25))
    panel = load_panel(store, NIFTY, VIX, special=[], step=5, min_minutes=360, close_flags=flags)
    row = panel.iloc[0]
    assert row.c == LAST_MINUTE and "26,150.55" in row.close_flag
    assert row.l <= row.c <= row.h and row.l == LAST_MINUTE  # the bar stays a valid OHLC around the stand-in
    plain = load_panel(store, NIFTY, VIX, special=[], step=5, min_minutes=360)
    assert plain.iloc[0].c == BAD and plain.iloc[0].close_flag is None


def test_forecasts_and_outcomes_never_use_the_flagged_close(store: ResearchStore) -> None:
    _fill_store(store, weekdays(date(2023, 1, 2), date(2026, 11, 27)))  # enough history for HAR
    nov27 = float(store.con.execute("SELECT close FROM daily_candles WHERE instrument_key=? AND "
                                    "session_date='2026-11-27'", (NIFTY,)).fetchone()[0])
    bad, last = BAD, LAST_MINUTE
    store.upsert_daily([daily(NOV30, nov27, max(bad, nov27) * 1.001, min(last, nov27) * 0.999, bad),
                        daily(NOV30, 16.0, 16.0, 16.0, 16.0, VIX)], at=AT)
    store.upsert_minutes(minutes(NOV30, last, base=nov27), at=AT)
    s = run_build(store, RCFG, configured_holidays=[], now=datetime(2026, 11, 30, 18, 0, tzinfo=IST))
    assert s.next_session == date(2026, 12, 1)
    assert any(w.startswith("daily close flagged, 2026-11-30") for w in s.warnings)
    fc = dict(store.con.execute("SELECT prev_close, data_issue FROM vol_forecasts WHERE session_date='2026-12-01'")
              .fetchone())
    assert fc["prev_close"] == pytest.approx(last) and "previous close flagged (2026-11-30" in fc["data_issue"]
    out = dict(store.con.execute("SELECT close FROM vol_outcomes WHERE session_date='2026-11-30'").fetchone())
    assert out["close"] == pytest.approx(last)
    used = store.con.execute("SELECT COUNT(*) FROM vol_forecasts WHERE ABS(prev_close - ?) < 0.01", (bad,))
    assert used.fetchone()[0] == 0
    raw = store.con.execute("SELECT close FROM daily_candles WHERE instrument_key=? AND session_date='2026-11-30'",
                            (NIFTY,)).fetchone()[0]
    assert raw == pytest.approx(bad)  # the raw candle is kept exactly as Upstox sent it


def test_the_committed_research_yaml_holds_the_close_check_settings() -> None:
    assert FC.max_close_diff_pct == 0.25 and FC.close_check_last_minute == time(15, 25)
