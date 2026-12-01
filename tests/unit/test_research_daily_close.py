"""Daily-close check: a NIFTY daily close far from BOTH the 15:00-15:29 average
of the 1-minute closes and the last 1-minute close is flagged and never used by
forecasts or outcomes (synthetic candles; the 30 Nov 2026 numbers are the test
case, the 3 Aug and 19 Mar 2026 shapes the genuine ones)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, datetime, time, timedelta
from pathlib import Path

import pytest

from core.clock import IST
from core.models import Candle
from research.__main__ import _nifty_daily
from research.audit.daily_close import close_flags, flagged_daily_closes
from research.config import load_research_config
from research.forecast.analysis import full_report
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


def ramp(day: date, a: float, b: float) -> list[Candle]:
    """Flat at ``a`` until 14:59, then a straight line to ``b`` at 15:29 (a move into the close)."""
    out = minutes(day, a, until=time(14, 59))
    t = datetime.combine(day, time(15, 0), tzinfo=IST)
    px = a
    for k in range(30):
        c = a + (b - a) * (k + 1) / 30
        out.append(Candle(instrument_key=NIFTY, timeframe_minutes=1, start=t, end=t + timedelta(minutes=1),
                          open=px, high=max(px, c) + 0.5, low=min(px, c) - 0.5, close=c))
        px, t = c, t + timedelta(minutes=1)
    return out


def flags_of(store: ResearchStore) -> dict[date, object]:
    return dict(flagged_daily_closes(store, NIFTY, max_diff_pct=FC.max_close_diff_pct,
                                     last_minute=FC.close_check_last_minute, window_from=FC.close_check_from,
                                     min_minutes=FC.close_check_min_minutes))


def test_the_30_november_close_is_flagged_and_a_normal_close_is_not(store: ResearchStore) -> None:
    store.upsert_daily([daily(date(2026, 11, 27), 25800.0, 25850.0, 25560.0, 25607.2),
                        daily(NOV30, 25700.0, 26160.0, 25690.0, BAD)], at=AT)
    store.upsert_minutes(minutes(date(2026, 11, 27), 25593.85) + minutes(NOV30, LAST_MINUTE), at=AT)
    flags = flagged_daily_closes(store, NIFTY, max_diff_pct=FC.max_close_diff_pct,
                                 last_minute=FC.close_check_last_minute, window_from=FC.close_check_from,
                                 min_minutes=FC.close_check_min_minutes)
    assert list(flags) == [NOV30]  # 27 Nov: 25,607.20 vs 25,593.85 = +0.05 %, a normal closing auction
    f = flags[NOV30]
    assert (f.daily_close, f.minute_close, f.minute_start.time()) == (BAD, LAST_MINUTE, time(15, 29))
    assert f.diff_pct == pytest.approx(0.689, abs=0.001) and f.avg_diff_pct == pytest.approx(0.689, abs=0.01)
    assert "26,150.55" in f.line() and "25,971.55" in f.line() and "never used" in f.line()


def test_a_close_after_a_move_into_the_close_is_genuine(store: ResearchStore) -> None:
    # 3 Aug 2026 shape: a rally into the close; the close sits on the last minute, +0.66 % above the average
    store.upsert_daily([daily(NOV30, 24400.0, 24800.0, 24390.0, 24774.30)], at=AT)
    store.upsert_minutes(ramp(NOV30, 24450.0, 24774.30), at=AT)
    assert flags_of(store) == {}


def test_a_close_near_the_half_hour_average_is_genuine(store: ResearchStore) -> None:
    # 19 Mar 2026 shape: the close is the half-hour average while the last minute is far away
    store.upsert_daily([daily(NOV30, 23200.0, 23250.0, 22950.0, 23090.0)], at=AT)
    store.upsert_minutes(ramp(NOV30, 23180.0, 23000.0), at=AT)  # average ~23,087, last 23,000 (-0.39 %)
    assert flags_of(store) == {}


def test_a_window_with_too_few_minutes_is_not_checked(store: ResearchStore) -> None:
    store.upsert_daily([daily(NOV30, 25700.0, 26160.0, 25690.0, BAD)], at=AT)
    store.upsert_minutes([c for c in minutes(NOV30, LAST_MINUTE) if not time(15, 0) <= c.start.time() < time(15, 10)]
                         , at=AT)  # 20 of 30 window minutes
    assert flags_of(store) == {}
    store.upsert_minutes(minutes(NOV30, LAST_MINUTE), at=AT)
    assert list(flags_of(store)) == [NOV30]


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


def test_the_nifty_daily_reader_never_returns_a_flagged_close(store: ResearchStore) -> None:
    # research.__main__._nifty_daily feeds the overnight shares of shadow, variants, E1, S1 and the regime context
    nov27 = date(2026, 11, 27)
    store.upsert_daily([daily(nov27, 25800.0, 25850.0, 25560.0, 25607.2),
                        daily(NOV30, 25700.0, 26160.0, 25690.0, BAD)], at=AT)
    store.upsert_minutes(minutes(nov27, 25593.85) + minutes(NOV30, LAST_MINUTE), at=AT)
    for fc in (FC, None):  # None: a caller that does not pass the settings gets the same protection
        d = _nifty_daily(store, NIFTY, fc).set_index("session_date")
        assert d.loc[NOV30, "c"] == LAST_MINUTE and d.loc[NOV30, "o"] == 25700.0
        assert d.loc[nov27, "c"] == 25607.2  # a genuine close is untouched
    raw = store.con.execute("SELECT close FROM daily_candles WHERE instrument_key=? AND session_date=?",
                            (NIFTY, NOV30.isoformat())).fetchone()[0]
    assert raw == pytest.approx(BAD)  # the raw candle is kept exactly as Upstox sent it


def test_the_report_current_state_never_uses_a_flagged_close(store: ResearchStore) -> None:
    _fill_store(store, weekdays(date(2023, 1, 2), date(2026, 11, 27)))
    nov27 = float(store.con.execute("SELECT close FROM daily_candles WHERE instrument_key=? AND "
                                    "session_date='2026-11-27'", (NIFTY,)).fetchone()[0])
    store.upsert_daily([daily(NOV30, nov27, max(BAD, nov27) * 1.001, min(LAST_MINUTE, nov27) * 0.999, BAD),
                        daily(NOV30, 16.0, 16.0, 16.0, 16.0, VIX)], at=AT)
    store.upsert_minutes(minutes(NOV30, LAST_MINUTE, base=nov27), at=AT)
    run_build(store, RCFG, configured_holidays=[], now=datetime(2026, 11, 30, 18, 0, tzinfo=IST))
    flags = close_flags(store, NIFTY, FC)
    cur = full_report(store, NIFTY, VIX, block=FC.block_bootstrap, close_flags=flags)["current"]
    assert cur["as_of"] == "2026-11-30" and cur["nifty_close"] == pytest.approx(LAST_MINUTE)
    unprotected = full_report(store, NIFTY, VIX, block=FC.block_bootstrap)["current"]
    assert unprotected["nifty_close"] == pytest.approx(BAD)  # the flags are what keeps the bad close out


def test_the_committed_research_yaml_holds_the_close_check_settings() -> None:
    assert FC.max_close_diff_pct == 0.25 and FC.close_check_last_minute == time(15, 25)
