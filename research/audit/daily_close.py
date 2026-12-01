"""Daily-close check: the NIFTY daily candle's close against the same day's
1-minute history, both from the research database.

Upstox sometimes publishes a daily close that the index never traded at:
on 30 Nov 2026 the index feed froze at 25,971.55 from 15:15 and the daily
candle closed at 26,150.55, while the owner's broker chart ended near
25,950-25,970.

Two references, because a genuine close sits near one of them:

* the AVERAGE of the 1-minute closes from ``close_check_from`` (15:00) to the
  last minute before the close (NSE's closing price is built from the last
  half hour), and
* the LAST 1-minute close (with a closing auction, the close is close to the
  last traded price even when the half-hour average lags a strong move:
  3 Aug 2026 is +0.78 % from its average and on its last minute).

A daily close more than ``max_close_diff_pct`` away from BOTH is FLAGGED.
Measured on 1,210 days with 1-minute history (2022-01 .. 2026-11): the
largest gap to the nearer reference on a genuine day is 0.066 %; 30 Nov 2026
is 0.689 % (+0.713 % from the average, +0.689 % from 15:29), so 0.25 % leaves
a clear margin either side. ``history`` prints a flagged day, and the forecast
panel never uses its close (the last 1-minute close stands in, and every
forecast built on it says so).

A day is checked only when its 1-minute history reaches
``close_check_last_minute`` (15:25) with at least ``close_check_min_minutes``
candles in the window; older days (no 1-minute data) are not checked. Pure
read of the store: the raw daily candle stays exactly as Upstox sent it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time

from research.store import ResearchStore


@dataclass(frozen=True)
class CloseFlag:
    day: date
    daily_close: float
    minute_close: float  # last 1-minute close before the close: the stand-in
    minute_start: datetime
    window_average: float
    diff_pct: float  # vs the last 1-minute close
    avg_diff_pct: float  # vs the window average

    def line(self) -> str:
        return (f"{self.day}: daily close {self.daily_close:,.2f} is {self.diff_pct:+.2f} % from the last 1-minute "
                f"close {self.minute_close:,.2f} ({self.minute_start:%H:%M}) and {self.avg_diff_pct:+.2f} % from the "
                f"{self.window_average:,.2f} average before the close: never used; the 1-minute close stands in")


def flagged_daily_closes(store: ResearchStore, key: str, *, max_diff_pct: float, last_minute: time,
                         window_from: time = time(15, 0), close_time: time = time(15, 30),
                         min_minutes: int = 25) -> dict[date, CloseFlag]:
    """Every complete daily candle of ``key`` whose close is more than ``max_diff_pct`` % away from both the
    average of that day's 1-minute closes in [``window_from``, ``close_time``) and its last 1-minute close."""
    lo, hi = window_from.strftime("%H:%M"), close_time.strftime("%H:%M")
    rows = store.con.execute(
        "SELECT d.session_date, d.close AS daily_close, w.avg_close, w.n, m.start_time, m.close AS minute_close"
        " FROM daily_candles d"
        " JOIN (SELECT substr(start_time, 1, 10) AS day, AVG(close) AS avg_close, COUNT(*) AS n,"
        "              MAX(start_time) AS last_start FROM minute_candles"
        "       WHERE instrument_key = ? AND interval_minutes = 1 AND complete = 1"
        "         AND substr(start_time, 12, 5) >= ? AND substr(start_time, 12, 5) < ?"
        "       GROUP BY substr(start_time, 1, 10)) w ON w.day = d.session_date"
        " JOIN minute_candles m ON m.instrument_key = ? AND m.interval_minutes = 1 AND m.start_time = w.last_start"
        " WHERE d.instrument_key = ? AND d.complete = 1 ORDER BY d.session_date", (key, lo, hi, key, key))
    out: dict[date, CloseFlag] = {}
    for r in rows:
        start = datetime.fromisoformat(str(r["start_time"]))
        if start.time() < last_minute or int(r["n"]) < min_minutes:
            continue
        daily, last, avg = float(r["daily_close"]), float(r["minute_close"]), float(r["avg_close"])
        pct_last, pct_avg = 100.0 * (daily - last) / last, 100.0 * (daily - avg) / avg
        if min(abs(pct_last), abs(pct_avg)) > max_diff_pct:
            day = date.fromisoformat(str(r["session_date"]))
            out[day] = CloseFlag(day, daily, last, start, avg, round(pct_last, 3), round(pct_avg, 3))
    return out


__all__ = ["CloseFlag", "flagged_daily_closes"]
