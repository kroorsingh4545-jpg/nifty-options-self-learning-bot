"""Daily Upstox market analytics: 1-minute PCR (+ spot) and end-of-day OI per
strike of the nearest NIFTY expiry, into the research database.

Step 2 of the daily research update (after ``history``), and a one-off import
of Upstox replies already saved by hand (``scratch/analytics-check/history``).
Review data only: nothing here is read by the trading bot.

Rules (``research.yaml`` ``pcr_oi``):

* Days: every trading day in the last ``lookback_days`` calendar days that is
  not saved yet (Upstox keeps about two weeks). Weekends and the bot's
  configured NSE holidays are skipped: for a holiday Upstox silently returns
  the previous session. If a year in the window has no holiday list, the run
  refuses instead of guessing. Today only from ``ready_at`` (15:40).
* Expiry of a day: the nearest NIFTY option expiry on or after it, from the
  contracts research has seen. None known: the run refuses (never guessed).
* Calls: at most ``max_calls`` per run, ``min_gap_seconds`` apart, GET only,
  never retried; the first HTTP 401 / 403 / 429 (or a token / scope failure)
  stops the run. Any other API error skips that request; it is tried again on
  the next run.
* A reply is rejected (not saved, tried again next run) when it is empty, when
  the PCR day is incomplete (last bucket before ``complete_at``), or when it is a
  copy of the previous saved day (same first ``copy_check_points`` spot values;
  for OI the same strike table).
* The close: Upstox's ``spot_closing_price`` is kept as ``api_close`` but used
  as ``close`` only when it did not JUMP: more than ``max_close_jump_pct`` away
  from BOTH the last spot before 15:30 and the average spot from
  ``close_avg_from`` (15:00) to 15:29 rejects it (owner decisions 2026-12-01;
  the same rule as the daily-candle check in ``research.audit.daily_close``:
  a genuine close sits near one of the two). 30 Nov 2026 is the example:
  25,971.55 at 15:29, average 25,964.89, close 26,150.55 (+0.69 % / +0.71 %).
  A FROZEN spot (the same value for ``close_freeze_minutes`` buckets up to 15:29;
  Upstox does this on many days, e.g. 15:15-15:29) is only a warning note: the
  close is still used. Frozen buckets, and a rejected close, are marked
  ``spot_suspect``.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from broker.errors import AuthError, BrokerAPIError, BrokerError, RateLimitError, TokenScopeError
from research.config import PcrOiSection
from research.sources import AnalyticsSource
from research.store import ResearchStore

STOP_STATUS = frozenset({401, 403, 429})
_FATAL = (AuthError, TokenScopeError, RateLimitError)


class PcrOiRefusedError(RuntimeError):
    """The run cannot be done safely (no holiday list, no known expiry)."""


@dataclass(frozen=True)
class CloseCheck:
    api_close: float | None
    close: float | None  # api_close only when not rejected
    flags: tuple[str, ...]  # why the close is rejected (never used)
    notes: tuple[str, ...]  # warnings only: the close is still used
    frozen_minutes: int
    jump: float | None  # api_close - the last spot before 15:30
    avg_jump: float | None  # api_close - the average spot from close_avg_from to 15:29
    suspect_minutes: frozenset[str]


@dataclass
class PcrOiSummary:
    calls: int = 0
    saved: list[str] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    flagged: list[str] = field(default_factory=list)
    noted: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    stopped: str | None = None

    def lines(self) -> list[str]:
        out = [f"saved: {s}" for s in self.saved]
        out += [f"REJECTED: {r}" for r in self.rejected]
        out += [f"ERROR: {e}" for e in self.errors]
        out += [f"CLOSE FLAGGED (never used as close): {f}" for f in self.flagged]
        out += [f"close note (warning only, close still used): {n}" for n in self.noted]
        out += [f"note: {s}" for s in self.skipped]
        if self.stopped:
            out.append(f"STOPPED: {self.stopped}")
        out.append(f"{self.calls} Upstox call(s)")
        return out

    @property
    def ok(self) -> bool:
        return self.stopped is None and not self.errors


# --------------------------------------------------------------------------- #
# Pure checks
# --------------------------------------------------------------------------- #


def _f(v: Any) -> float | None:
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def insights(data: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    rows = (data or {}).get("insights") or []
    return sorted((dict(r) for r in rows if isinstance(r, Mapping) and r.get("time")), key=lambda r: str(r["time"]))


def oi_rows(data: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    rows = (data or {}).get("call_put_oi_data_list") or []
    out = [{"strike": _f(r.get("strike_price")), "call_oi": _f(r.get("call_oi")), "put_oi": _f(r.get("put_oi"))}
           for r in rows if isinstance(r, Mapping)]
    return sorted((r for r in out if r["strike"] is not None), key=lambda r: r["strike"])


def check_close(points: Sequence[Mapping[str, Any]], api_close: float | None, s: PcrOiSection) -> CloseCheck:
    """Reject a close far from both the last spot and the half-hour average; note (only) a frozen spot."""
    close_hhmm = s.close_time.strftime("%H:%M")
    before: list[tuple[str, float]] = []
    for p in points:
        v = _f(p.get("spot_price"))
        if str(p["time"]) < close_hhmm and v is not None:
            before.append((str(p["time"]), v))
    after = [str(p["time"]) for p in points if str(p["time"]) >= close_hhmm]
    flags: list[str] = []
    notes: list[str] = []
    frozen, jump, avg_jump = 0, None, None
    avg_from = s.close_avg_from.strftime("%H:%M")
    window = [v for t, v in before if t >= avg_from]
    suspect: set[str] = set()
    if not before:
        flags.append(f"NO SPOT BEFORE {close_hhmm}")
    else:
        last_t, last_v = before[-1]
        run = [last_t]
        for t, v in reversed(before[:-1]):
            if v != last_v:
                break
            run.append(t)
        frozen = len(run)
        if frozen >= s.close_freeze_minutes:
            notes.append(f"FROZEN {run[-1]}-{last_t} ({frozen} min at {last_v:,.2f})")
            suspect.update(run)
        if api_close is not None:
            jump = round(api_close - last_v, 2)
            pct = 100 * jump / last_v
            avg = sum(window) / len(window) if window else last_v
            avg_jump = round(api_close - avg, 2)
            avg_pct = 100 * avg_jump / avg
            if min(abs(pct), abs(avg_pct)) > s.max_close_jump_pct:
                flags.append(f"JUMP {jump:+,.2f} ({pct:+.2f} %) from {last_t} and {avg_pct:+.2f} % from the "
                             f"{avg_from}-{last_t} average {avg:,.2f} to the close {api_close:,.2f}")
    if api_close is None:
        flags.append("NO CLOSE FROM UPSTOX")
    if flags:
        suspect.update(after)
    return CloseCheck(api_close=api_close, close=None if flags else api_close, flags=tuple(flags),
                      notes=tuple(notes), frozen_minutes=frozen, jump=jump, avg_jump=avg_jump,
                      suspect_minutes=frozenset(suspect))


def pcr_reject_reason(data: Mapping[str, Any] | None, previous_spots: Sequence[float], s: PcrOiSection) -> str | None:
    pts = insights(data)
    if not pts:
        return "no data (outside Upstox's ~2-week window, or not published yet)"
    last = str(pts[-1]["time"])
    # Complete = the last bucket is AT OR AFTER complete_at (Upstox may publish up to 15:45 or later).
    # "HH:MM" strings compare in time order, as everywhere in this module.
    if last < s.complete_at.strftime("%H:%M"):
        return f"incomplete day (last bucket {last}, need {s.complete_at:%H:%M} or later)"
    sig = tuple(_f(p.get("spot_price")) for p in pts[:s.copy_check_points])
    if previous_spots and sig == tuple(previous_spots[:s.copy_check_points]):
        return "same spot path as the previous saved day (a holiday copy?)"
    return None


def oi_reject_reason(data: Mapping[str, Any] | None,
                     previous: Sequence[tuple[float, float | None, float | None]]) -> str | None:
    rows = oi_rows(data)
    if not rows:
        return "no data (outside Upstox's ~2-week window, or not published yet)"
    if previous and tuple((r["strike"], r["call_oi"], r["put_oi"]) for r in rows) == tuple(previous):
        return "same OI table as the previous saved day (a holiday copy?)"
    return None


def trading_days(today: date, now: datetime, s: PcrOiSection, *, is_trading_day: Callable[[date], bool],
                 holidays_known: Callable[[int], bool]) -> list[date]:
    """Trading days in the look-back window (today only from ``ready_at``). Refuses without a holiday list."""
    start = today - timedelta(days=s.lookback_days)
    missing = sorted({y for y in (start.year, today.year) if not holidays_known(y)})
    if missing:
        raise PcrOiRefusedError(
            f"no NSE trading holidays configured for {', '.join(map(str, missing))}: refusing to guess which days "
            "were sessions (a holiday would be saved as a copy of the previous day). Add the holiday list first.")
    days = [start + timedelta(days=i) for i in range((today - start).days + 1)]
    days = [d for d in days if is_trading_day(d)]
    if today in days and now.time() < s.ready_at:
        days.remove(today)
    return days


def expiry_for(day: date, expiries: Iterable[date]) -> date | None:
    later = [e for e in expiries if e >= day]
    return min(later) if later else None


# --------------------------------------------------------------------------- #
# Saving
# --------------------------------------------------------------------------- #


def _save_pcr(store: ResearchStore, day: date, key: str, expiry: date, data: Mapping[str, Any], s: PcrOiSection,
              source: str, fetched_at: str | None, summary: PcrOiSummary) -> None:
    pts = insights(data)
    chk = check_close(pts, _f(data.get("spot_closing_price")), s)
    store.save_pcr_day(
        {"session_date": day.isoformat(), "underlying_key": key, "expiry": expiry.isoformat(),
         "bucket_minutes": s.bucket_interval, "points": len(pts), "first_time": str(pts[0]["time"]),
         "last_time": str(pts[-1]["time"]), "day_pcr": _f(data.get("pcr")), "api_close": chk.api_close,
         "close": chk.close, "close_flags": "; ".join(chk.flags), "close_notes": "; ".join(chk.notes),
         "frozen_minutes": chk.frozen_minutes,
         "close_jump": chk.jump, "source": source, "fetched_at": fetched_at},
        [{"minute": str(p["time"]), "pcr": _f(p.get("pcr")), "spot": _f(p.get("spot_price")),
          "spot_suspect": str(p["time"]) in chk.suspect_minutes} for p in pts])
    summary.saved.append(f"pcr {day} (exp {expiry}): {len(pts)} buckets {pts[0]['time']}-{pts[-1]['time']}, "
                         f"close {chk.close if chk.close is not None else 'NOT USED'}")
    if chk.notes:
        summary.noted.append(f"{day}: {'; '.join(chk.notes)}")
    if chk.flags:
        summary.flagged.append(f"{day}: Upstox close {chk.api_close}: {'; '.join(chk.flags)}")
        candle = store.daily_close(key, day)
        if candle is not None and chk.api_close is not None and abs(candle - chk.api_close) < 0.01:
            summary.flagged.append(f"{day}: WARNING the NIFTY daily candle in history carries the same flagged "
                                   f"close {candle:,.2f}; anything reading daily_candles sees it")


def _save_oi(store: ResearchStore, day: date, key: str, expiry: date, data: Mapping[str, Any], source: str,
             fetched_at: str | None, summary: PcrOiSummary) -> None:
    rows = oi_rows(data)
    store.save_oi_day({"session_date": day.isoformat(), "underlying_key": key, "expiry": expiry.isoformat(),
                       "strikes": len(rows), "total_calls": _f(data.get("total_calls")),
                       "total_puts": _f(data.get("total_puts")), "source": source, "fetched_at": fetched_at}, rows)
    summary.saved.append(f"oi {day} (exp {expiry}): {len(rows)} strikes")


def _accept(store: ResearchStore, kind: str, day: date, key: str, expiry: date, data: Mapping[str, Any] | None,
            s: PcrOiSection, source: str, fetched_at: str | None, summary: PcrOiSummary) -> None:
    if kind == "pcr":
        reason = pcr_reject_reason(data, store.pcr_spots_before(day, s.copy_check_points), s)
    else:
        reason = oi_reject_reason(data, store.oi_strikes_before(day))
    if reason or data is None:
        summary.rejected.append(f"{kind} {day} (exp {expiry}): {reason}")
        return
    if kind == "pcr":
        _save_pcr(store, day, key, expiry, data, s, source, fetched_at, summary)
    else:
        _save_oi(store, day, key, expiry, data, source, fetched_at, summary)


# --------------------------------------------------------------------------- #
# Download (daily step) and one-off import
# --------------------------------------------------------------------------- #


async def download_pcr_oi(source: AnalyticsSource, store: ResearchStore, key: str, s: PcrOiSection, *,
                          now: datetime, is_trading_day: Callable[[date], bool],
                          holidays_known: Callable[[int], bool], sleep: Callable[[float], Awaitable[None]],
                          monotonic: Callable[[], float]) -> PcrOiSummary:
    summary = PcrOiSummary()
    days = trading_days(now.date(), now, s, is_trading_day=is_trading_day, holidays_known=holidays_known)
    have = {"pcr": store.pcr_saved_days(), "oi": store.oi_saved_days()}
    todo = [(d, k) for d in days for k in ("pcr", "oi") if d not in have[k]]
    if not todo:
        summary.skipped.append("every trading day in the window is already saved")
        return summary
    expiries = store.observed_expiries(key)
    expiry: dict[date, date] = {}
    for d in sorted({d for d, _ in todo}):
        e = expiry_for(d, expiries)
        if e is None:
            raise PcrOiRefusedError(f"no NIFTY option expiry on or after {d} in the research contracts; run "
                                    "`python -m research contracts` (after 15:40) first. The expiry is never guessed.")
        expiry[d] = e
    last: float | None = None
    for d, kind in todo:
        if summary.calls >= s.max_calls:
            summary.stopped = f"call cap {s.max_calls} reached; run again to continue"
            break
        if last is not None:
            wait = last + s.min_gap_seconds - monotonic()
            if wait > 0:
                await sleep(wait)
        summary.calls += 1
        try:
            if kind == "pcr":
                data = await source.get_market_pcr(key, expiry[d], d, s.bucket_interval)
            else:
                data = await source.get_market_oi(key, expiry[d], d)
        except _FATAL as exc:
            summary.stopped = f"{kind} {d}: {type(exc).__name__}: {exc}"
            break
        except BrokerAPIError as exc:
            if exc.status_code in STOP_STATUS:
                summary.stopped = f"{kind} {d}: {exc}"
                break
            summary.errors.append(f"{kind} {d}: {exc}")
            continue
        except BrokerError as exc:
            summary.errors.append(f"{kind} {d}: {type(exc).__name__}: {exc}")
            continue
        finally:
            last = monotonic()
        _accept(store, kind, d, key, expiry[d], data, s, "API", now.isoformat(timespec="seconds"), summary)
    return summary


def _saved_reply(path: Path, key: str) -> tuple[date, dict[str, Any], str | None] | None:
    """(expiry, data, fetched_at) of one saved Upstox reply, or None when it is not a usable 200 reply.

    A file that cannot be read or parsed (truncated, not JSON, wrong shape, bad expiry date) is also None:
    the import rejects that one file and goes on with the rest."""
    try:
        rec = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    if not isinstance(rec, dict):
        return None
    params = rec.get("params")
    body = rec.get("body")
    if not isinstance(params, dict) or not isinstance(body, dict):
        return None
    if rec.get("status") != 200 or params.get("instrument_key") != key:
        return None
    data = body.get("data")
    if not isinstance(data, dict) or not params.get("expiry"):
        return None
    try:
        expiry = date.fromisoformat(str(params["expiry"]))
    except ValueError:
        return None
    fetched = rec.get("fetched_at")
    return expiry, data, fetched if isinstance(fetched, str) else None


def import_saved(store: ResearchStore, directory: Path, key: str, s: PcrOiSection, *,
                 is_trading_day: Callable[[date], bool]) -> PcrOiSummary:
    """Import saved replies ``pcr_1m_<date>.json`` / ``oi_<date>.json`` (in ``directory`` or its ``raw``),
    with the same checks as a download. Days already saved are left alone, so it is safe to run again."""
    summary = PcrOiSummary()
    folder = directory / "raw" if (directory / "raw").is_dir() else directory
    files: list[tuple[date, str, Path]] = []
    for kind, prefix in (("pcr", "pcr_1m_"), ("oi", "oi_")):
        for p in folder.glob(f"{prefix}????-??-??.json"):
            try:
                files.append((date.fromisoformat(p.stem[-10:]), kind, p))
            except ValueError:
                summary.rejected.append(f"{kind}: {p.name} has no valid date in its name")
    if not files:
        summary.skipped.append(f"no saved replies in {folder}")
        return summary
    have = {"pcr": store.pcr_saved_days(), "oi": store.oi_saved_days()}
    for d, kind, p in sorted(files, key=lambda x: (x[0], x[1] != "pcr")):
        if d in have[kind]:
            summary.skipped.append(f"{kind} {d}: already saved")
            continue
        if not is_trading_day(d):
            summary.rejected.append(f"{kind} {d}: not a trading day (weekend or configured holiday)")
            continue
        got = _saved_reply(p, key)
        if got is None:
            summary.rejected.append(f"{kind} {d}: {p.name} is unreadable or not a usable Upstox 200 reply for {key}")
            continue
        exp, data, fetched_at = got
        _accept(store, kind, d, key, exp, data, s, "IMPORT", fetched_at, summary)
    return summary


__all__ = ["CloseCheck", "PcrOiRefusedError", "PcrOiSummary", "check_close", "download_pcr_oi", "expiry_for",
           "import_saved", "oi_reject_reason", "pcr_reject_reason", "trading_days"]
