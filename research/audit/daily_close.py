"""Daily-close check: the NIFTY daily candle's close against the same day's
last 1-minute candle close, both from the research database.

Upstox sometimes publishes a daily close that the index never traded at:
on 30 Nov 2026 the index feed froze at 25,971.55 from 15:15 and the daily
candle closed at 26,150.55 (+0.69 %), while the owner's broker chart ended
near 25,950-25,970. A day whose daily close is more than
``forecast.max_close_diff_pct`` away from its last 1-minute close is FLAGGED:
``history`` prints it, and the forecast panel never uses that close (the last
1-minute close stands in for it, and every forecast built on it says so).

A day is checked only when it has 1-minute history reaching
``forecast.close_check_last_minute`` (15:25); older days (no 1-minute data)
are not checked. Pure read of the store: nothing is changed, the raw daily
candle stays exactly as Upstox sent it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time

from research.store import ResearchStore


@dataclass(frozen=True)
class CloseFlag:
    day: date
    daily_close: float
    minute_close: float
    minute_start: datetime
    diff_pct: float

    def line(self) -> str:
        return (f"{self.day}: daily close {self.daily_close:,.2f} vs last 1-minute close {self.minute_close:,.2f} "
                f"({self.minute_start:%H:%M}), {self.diff_pct:+.2f} %: never used; the 1-minute close stands in")


def flagged_daily_closes(store: ResearchStore, key: str, *, max_diff_pct: float,
                         last_minute: time) -> dict[date, CloseFlag]:
    """Every complete daily candle of ``key`` whose close is more than ``max_diff_pct`` % away from that
    day's last complete 1-minute close (days whose 1-minute history ends before ``last_minute`` are skipped)."""
    rows = store.con.execute(
        "SELECT d.session_date, d.close AS daily_close, m.start_time, m.close AS minute_close"
        " FROM daily_candles d"
        " JOIN (SELECT substr(start_time, 1, 10) AS day, MAX(start_time) AS last_start FROM minute_candles"
        "       WHERE instrument_key = ? AND interval_minutes = 1 AND complete = 1"
        "       GROUP BY substr(start_time, 1, 10)) l ON l.day = d.session_date"
        " JOIN minute_candles m ON m.instrument_key = ? AND m.interval_minutes = 1 AND m.start_time = l.last_start"
        " WHERE d.instrument_key = ? AND d.complete = 1 ORDER BY d.session_date", (key, key, key))
    out: dict[date, CloseFlag] = {}
    for r in rows:
        start = datetime.fromisoformat(str(r["start_time"]))
        if start.time() < last_minute:
            continue
        daily, minute = float(r["daily_close"]), float(r["minute_close"])
        pct = 100.0 * (daily - minute) / minute
        if abs(pct) > max_diff_pct:
            day = date.fromisoformat(str(r["session_date"]))
            out[day] = CloseFlag(day, daily, minute, start, round(pct, 3))
    return out


__all__ = ["CloseFlag", "flagged_daily_closes"]
