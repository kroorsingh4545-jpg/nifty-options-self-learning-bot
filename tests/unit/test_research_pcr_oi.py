"""Daily Upstox PCR / OI step (`python -m research pcr-oi`): SYNTHETIC replies and
mocked HTTP only, no network."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from broker.errors import BrokerAPIError, RateLimitError, TokenExpiredError
from core.clock import IST
from core.enums import UpstoxTokenType
from research.collect.pcr_oi import (
    PcrOiRefusedError,
    check_close,
    download_pcr_oi,
    import_saved,
    insights,
    pcr_reject_reason,
    trading_days,
)
from research.config import PcrOiSection, load_research_config
from research.sources import ReadOnlyAnalyticsSource
from research.store import SCHEMA_VERSION, ResearchStore
from tests.unit.test_upstox_rest import Harness, err, ok

KEY = "NSE_INDEX|Nifty 50"
HOLIDAY = date(2026, 11, 24)
S = PcrOiSection()
NOW = datetime(2026, 12, 1, 16, 0, tzinfo=IST)  # Tuesday after 15:40


def is_trading_day(d: date) -> bool:
    return d.weekday() < 5 and d != HOLIDAY


def known(_year: int) -> bool:
    return True


def minutes(last: str = "15:40") -> list[str]:
    out, t = [], datetime(2026, 1, 1, 9, 15)
    while t.strftime("%H:%M") <= last:
        out.append(t.strftime("%H:%M"))
        t += timedelta(minutes=1)
    return out


def pcr_data(base: float, *, jump: float = 0.0, freeze_from: str | None = None, last: str = "15:40") -> dict[str, Any]:
    """A PCR reply: spot wiggles every minute; optionally frozen from ``freeze_from`` to 15:29;
    from 15:30 on the spot is the close = 15:29 spot + ``jump``."""
    times, spots, spot = minutes(last), [], base
    for i, m in enumerate(times):
        if m < "15:30" and not (freeze_from and m > freeze_from):
            spot = base + (i % 7) * 1.5
        spots.append(spot)
    pre = [v for m, v in zip(times, spots, strict=True) if m < "15:30"][-1]
    close = round(pre + jump, 2)
    pts = [{"time": m, "pcr": 1.0 + i / 1000, "spot_price": close if m >= "15:30" else v}
           for i, (m, v) in enumerate(zip(times, spots, strict=True))]
    return {"instrument_key": KEY, "pcr": 1.1, "spot_closing_price": close, "insights": pts}


def oi_data(seed: int) -> dict[str, Any]:
    rows = [{"strike_price": 25000.0 + 50 * i, "call_oi": 1000.0 * (i + seed), "put_oi": 900.0 * (i + seed)}
            for i in range(10)]
    return {"total_calls": sum(r["call_oi"] for r in rows), "total_puts": sum(r["put_oi"] for r in rows),
            "spot_closing_price": 26000.0, "call_put_oi_data_list": rows}


class FakeAnalytics:
    def __init__(self, pcr: dict[date, Any] | None = None, oi: dict[date, Any] | None = None) -> None:
        self.pcr = pcr or {}
        self.oi = oi or {}
        self.calls: list[tuple[str, date, date]] = []

    async def get_market_pcr(self, underlying_key: str, expiry: date, day: date, bucket_interval: int = 1) -> Any:
        assert underlying_key == KEY and bucket_interval == 1
        self.calls.append(("pcr", day, expiry))
        return self._answer(self.pcr, day)

    async def get_market_oi(self, underlying_key: str, expiry: date, day: date) -> Any:
        self.calls.append(("oi", day, expiry))
        return self._answer(self.oi, day)

    @staticmethod
    def _answer(table: dict[date, Any], day: date) -> Any:
        v = table.get(day, {})
        if isinstance(v, Exception):
            raise v
        return v


class FakeTime:
    def __init__(self) -> None:
        self.t = 0.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.t

    async def sleep(self, s: float) -> None:
        self.sleeps.append(s)
        self.t += s


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ResearchStore]:
    s = ResearchStore.open(tmp_path / "research.db")
    with s.con:
        for exp in ("2026-11-17", "2026-11-25", "2026-12-01", "2026-12-08"):
            s.con.execute("INSERT INTO contracts VALUES (?,?,?,?,?,?,?,?,?,?)",
                          (f"NSE_FO|{exp}", f"NIFTY {exp} CE", KEY, "CE", 26000.0, exp, 65, 1, exp, exp))
    yield s
    s.close()


async def run(store: ResearchStore, src: FakeAnalytics, *, s: PcrOiSection = S, now: datetime = NOW,
              clock: FakeTime | None = None, holidays_known: Callable[[int], bool] = known) -> Any:
    ft = clock or FakeTime()
    return await download_pcr_oi(src, store, KEY, s, now=now, is_trading_day=is_trading_day,
                                 holidays_known=holidays_known, sleep=ft.sleep, monotonic=ft.monotonic)


SHORT = PcrOiSection(lookback_days=3)  # 28 Nov .. 1 Dec: sessions 30 Nov and 1 Dec


# --------------------------------------------------------------------------- #
# The close: a jump of more than 0.25 % -> never used; a freeze -> warning note only
# --------------------------------------------------------------------------- #


def test_the_30_november_close_is_rejected_for_its_jump() -> None:
    data = pcr_data(25960.0, jump=179.0, freeze_from="15:15")
    chk = check_close(insights(data), data["spot_closing_price"], S)
    assert chk.close is None and chk.api_close == data["spot_closing_price"]
    assert chk.frozen_minutes == 15 and chk.jump == 179.0
    assert len(chk.flags) == 1 and chk.flags[0].startswith("JUMP +179.00 (+0.69 %)")
    assert len(chk.notes) == 1 and chk.notes[0].startswith("FROZEN 15:15-15:29 (15 min")
    assert {"15:15", "15:29", "15:30", "15:40"} <= chk.suspect_minutes and "15:14" not in chk.suspect_minutes


def test_a_normal_close_is_used() -> None:
    data = pcr_data(25300.0, jump=13.35)  # 0.05 %: the close is a 30-minute average, small moves are normal
    chk = check_close(insights(data), data["spot_closing_price"], S)
    assert chk.flags == () == chk.notes and chk.close == data["spot_closing_price"] and not chk.suspect_minutes


def test_a_frozen_spell_alone_is_only_a_note_and_the_close_is_used() -> None:
    # 23 / 25 / 27 Nov 2026: Upstox's spot sat still 15:15-15:29, the close moved 13-28 points (normal)
    for jump in (-16.75, 28.0, 13.35):
        data = pcr_data(25600.0, jump=jump, freeze_from="15:15")
        chk = check_close(insights(data), data["spot_closing_price"], S)
        assert chk.flags == () and chk.close == data["spot_closing_price"], jump
        assert chk.notes[0].startswith("FROZEN 15:15-15:29 (15 min")
        assert chk.suspect_minutes == {f"15:{m}" for m in range(15, 30)}  # the stale buckets, not the close


def test_a_jump_alone_rejects_the_close() -> None:
    jumped = pcr_data(25600.0, jump=-90.0)  # -0.35 %
    chk = check_close(insights(jumped), jumped["spot_closing_price"], S)
    assert chk.close is None and chk.frozen_minutes == 1 and chk.notes == ()
    assert chk.flags == (chk.flags[0],) and chk.flags[0].startswith("JUMP -90.00 (-0.35 %)")


def test_a_jump_at_the_limit_is_still_used() -> None:
    data = pcr_data(25600.0, jump=60.0)  # +0.23 % <= 0.25 %
    assert check_close(insights(data), data["spot_closing_price"], S).close == data["spot_closing_price"]


def ramp_data(start: float, end: float, close: float) -> dict[str, Any]:
    """Spot flat at ``start`` until 14:59, a straight line to ``end`` at 15:29, then ``close`` from 15:30."""
    pts = []
    for i, m in enumerate(minutes()):
        if m < "15:00":
            v = start + (i % 7) * 1.5
        elif m < "15:30":
            k = int(m[3:]) + 1
            v = round(start + (end - start) * k / 30, 2)
        else:
            v = close
        pts.append({"time": m, "pcr": 1.0, "spot_price": v})
    return {"instrument_key": KEY, "pcr": 1.0, "spot_closing_price": close, "insights": pts}


def test_a_close_after_a_rally_into_the_close_is_used() -> None:
    # 3 Aug 2026 shape: the close is on the last spot, +0.64 % above the 15:00-15:29 average
    data = ramp_data(24450.0, 24774.30, 24774.30)
    chk = check_close(insights(data), data["spot_closing_price"], S)
    assert chk.close == 24774.30 and chk.flags == () and chk.jump == 0.0
    assert chk.avg_jump is not None and chk.avg_jump > 150


def test_a_close_on_the_half_hour_average_is_used() -> None:
    # 19 Mar 2026 shape: the close is the half-hour average while the last spot is 0.39 % away
    data = ramp_data(23180.0, 23000.0, 23090.0)
    chk = check_close(insights(data), data["spot_closing_price"], S)
    assert chk.close == 23090.0 and chk.flags == () and chk.jump == 90.0
    assert chk.avg_jump is not None and abs(chk.avg_jump) < 10


def test_the_30_november_close_is_far_from_both_references() -> None:
    data = pcr_data(25960.0, jump=179.0, freeze_from="15:15")
    chk = check_close(insights(data), data["spot_closing_price"], S)
    assert chk.close is None and chk.jump == 179.0 and chk.avg_jump is not None and chk.avg_jump > 179.0
    assert "from the 15:00-15:29 average" in chk.flags[0]


def test_a_short_flat_spell_is_not_a_freeze() -> None:
    data = pcr_data(25600.0, freeze_from="15:22")  # 8 identical minutes < 10
    chk = check_close(insights(data), data["spot_closing_price"], S)
    assert chk.frozen_minutes == 8 and chk.close is not None and chk.notes == ()


# --------------------------------------------------------------------------- #
# Which days
# --------------------------------------------------------------------------- #


def test_weekends_and_holidays_are_skipped_and_today_waits_for_1540() -> None:
    days = trading_days(NOW.date(), NOW, S, is_trading_day=is_trading_day, holidays_known=known)
    assert days[0] == date(2026, 11, 17) and days[-1] == date(2026, 12, 1)
    assert HOLIDAY not in days and date(2026, 11, 28) not in days and len(days) == 10
    early = NOW.replace(hour=15, minute=39)
    assert date(2026, 12, 1) not in trading_days(early.date(), early, S, is_trading_day=is_trading_day,
                                                  holidays_known=known)


def test_no_holiday_list_for_a_year_in_the_window_refuses() -> None:
    jan = datetime(2027, 1, 5, 16, 0, tzinfo=IST)  # window reaches back into 2026
    with pytest.raises(PcrOiRefusedError, match="2027"):
        trading_days(jan.date(), jan, S, is_trading_day=is_trading_day, holidays_known=lambda y: y == 2026)


async def test_the_download_refuses_without_holidays_and_calls_nothing(store: ResearchStore) -> None:
    src = FakeAnalytics()
    with pytest.raises(PcrOiRefusedError):
        await run(store, src, holidays_known=lambda _y: False)
    assert src.calls == []


async def test_no_known_expiry_refuses_instead_of_guessing(tmp_path: Path) -> None:
    empty = ResearchStore.open(tmp_path / "empty.db")
    src = FakeAnalytics()
    with pytest.raises(PcrOiRefusedError, match="expiry"):
        await run(empty, src, s=SHORT)
    assert src.calls == []
    empty.close()


# --------------------------------------------------------------------------- #
# Download
# --------------------------------------------------------------------------- #


async def test_complete_days_are_saved_with_their_nearest_expiry_and_spaced_calls(store: ResearchStore) -> None:
    src = FakeAnalytics(pcr={date(2026, 11, 30): pcr_data(25960.0, jump=179.0, freeze_from="15:15"),
                             date(2026, 12, 1): pcr_data(26050.0, jump=20.0, freeze_from="15:15")},
                        oi={date(2026, 11, 30): oi_data(1), date(2026, 12, 1): oi_data(2)})
    ft = FakeTime()
    res = await run(store, src, s=SHORT, clock=ft)
    assert res.ok and res.calls == 4 and len(res.saved) == 4
    assert [c[2] for c in src.calls] == [date(2026, 12, 1)] * 4  # 1 Dec is its own expiry day
    assert ft.sleeps == [pytest.approx(1.2)] * 3
    bad = store.pcr_day(date(2026, 11, 30))
    assert bad is not None and bad["close"] is None and bad["api_close"] == pytest.approx(26150.0, abs=20)
    assert bad["close_flags"].startswith("JUMP +179.00") and "FROZEN" not in bad["close_flags"]
    assert bad["close_notes"].startswith("FROZEN 15:15-15:29") and bad["source"] == "API"
    frozen_only = store.pcr_day(date(2026, 12, 1))  # frozen 15:15-15:29 but a normal close: used, with a note
    assert frozen_only is not None and frozen_only["close"] == frozen_only["api_close"]
    assert frozen_only["close_flags"] == "" and frozen_only["close_notes"].startswith("FROZEN 15:15-15:29")

    def suspect(day: str) -> int:
        return int(store.con.execute("SELECT COUNT(*) FROM pcr_minutes WHERE session_date=? AND spot_suspect=1",
                                     (day,)).fetchone()[0])

    assert suspect("2026-11-30") == 15 + 11  # 15:15-15:29 frozen, 15:30-15:40 the rejected close
    assert suspect("2026-12-01") == 15  # only the stale buckets; the close is fine
    assert len(res.flagged) == 1 and "2026-11-30" in res.flagged[0]
    assert [n[:10] for n in res.noted] == ["2026-11-30", "2026-12-01"]
    assert any(line.startswith("close note (warning only, close still used): 2026-12-01") for line in res.lines())
    assert store.count("oi_strikes") == 20
    again = await run(store, src, s=SHORT)
    assert again.calls == 0 and "already saved" in again.skipped[0]


async def test_a_flagged_close_also_in_the_daily_candle_is_warned_about(store: ResearchStore) -> None:
    data = pcr_data(25960.0, jump=179.0, freeze_from="15:15")
    with store.con:
        store.con.execute("INSERT INTO daily_candles VALUES (?,?,?,?,?,?,?,?,?,?)",
                          (KEY, "2026-11-30", 25900.0, 26200.0, 25800.0, data["spot_closing_price"], 0, None, 1,
                           "2026-11-30T19:00:00+05:30"))
    src = FakeAnalytics(pcr={date(2026, 11, 30): data, date(2026, 12, 1): pcr_data(26050.0)},
                        oi={date(2026, 11, 30): oi_data(1), date(2026, 12, 1): oi_data(2)})
    res = await run(store, src, s=SHORT)
    assert any("daily candle" in f and "2026-11-30" in f for f in res.flagged)


async def test_incomplete_empty_and_copied_days_are_rejected_and_retried(store: ResearchStore) -> None:
    same = pcr_data(26000.0)
    src = FakeAnalytics(pcr={date(2026, 11, 30): same, date(2026, 12, 1): same},  # 1 Dec copies 30 Nov
                        oi={date(2026, 11, 30): oi_data(1), date(2026, 12, 1): {}})  # 1 Dec OI empty
    res = await run(store, src, s=SHORT)
    assert len(res.saved) == 2 and len(res.rejected) == 2
    assert any("same spot path" in r for r in res.rejected) and any("no data" in r for r in res.rejected)
    assert store.pcr_saved_days() == {date(2026, 11, 30)} and store.oi_saved_days() == {date(2026, 11, 30)}
    src.pcr[date(2026, 12, 1)] = pcr_data(26100.0, last="15:35")  # still publishing
    src.oi[date(2026, 12, 1)] = oi_data(1)  # same table as 30 Nov
    res = await run(store, src, s=SHORT)
    assert res.calls == 2 and any("incomplete day (last bucket 15:35" in r for r in res.rejected)
    assert any("same OI table" in r for r in res.rejected)
    src.pcr[date(2026, 12, 1)] = pcr_data(26100.0)
    src.oi[date(2026, 12, 1)] = oi_data(3)
    res = await run(store, src, s=SHORT)
    assert res.calls == 2 and len(res.saved) == 2


@pytest.mark.parametrize(("last", "complete"), [("15:40", True), ("15:45", True), ("15:59", True),
                                                ("15:39", False), ("14:30", False)])
def test_a_day_is_complete_when_its_last_bucket_is_at_or_after_15_40(last: str, complete: bool) -> None:
    # 8-10 Dec 2026: Upstox published buckets up to 15:45 and the old "== 15:40" rule rejected full days.
    reason = pcr_reject_reason(pcr_data(26000.0, last=last), [], S)
    if complete:
        assert reason is None
    else:
        assert reason == f"incomplete day (last bucket {last}, need 15:40 or later)"


async def test_a_day_ending_at_15_45_is_downloaded_and_saved(store: ResearchStore) -> None:
    src = FakeAnalytics(pcr={date(2026, 11, 30): pcr_data(26000.0, last="15:45"),
                             date(2026, 12, 1): pcr_data(26100.0, last="14:30")},  # really stops early
                        oi={date(2026, 11, 30): oi_data(1), date(2026, 12, 1): oi_data(2)})
    res = await run(store, src, s=SHORT)
    assert store.pcr_saved_days() == {date(2026, 11, 30)}
    assert any("pcr 2026-11-30" in m and "09:15-15:45" in m for m in res.saved)
    assert res.rejected == ["pcr 2026-12-01 (exp 2026-12-01): incomplete day (last bucket 14:30, need 15:40 or later)"]
    row = store.con.execute("SELECT last_time, points FROM pcr_days WHERE session_date='2026-11-30'").fetchone()
    assert tuple(row) == ("15:45", len(minutes("15:45")))


async def test_at_most_twelve_calls_per_run(store: ResearchStore) -> None:
    days = trading_days(NOW.date(), NOW, S, is_trading_day=is_trading_day, holidays_known=known)
    src = FakeAnalytics(pcr={d: pcr_data(25000.0 + 100 * i) for i, d in enumerate(days)},
                        oi={d: oi_data(i) for i, d in enumerate(days)})
    res = await run(store, src)
    assert res.calls == 12 and len(src.calls) == 12 and "call cap 12" in (res.stopped or "")
    res = await run(store, src)
    assert res.calls == 8 and res.stopped is None and len(store.pcr_saved_days()) == 10


@pytest.mark.parametrize("exc", [TokenExpiredError("HTTP 401"), BrokerAPIError(403, "UDAPI1", "forbidden"),
                                 RateLimitError("HTTP 429")], ids=["401", "403", "429"])
async def test_the_first_401_403_or_429_stops_the_run(store: ResearchStore, exc: Exception) -> None:
    src = FakeAnalytics(pcr={date(2026, 11, 30): exc, date(2026, 12, 1): pcr_data(26050.0)},
                        oi={date(2026, 11, 30): oi_data(1), date(2026, 12, 1): oi_data(2)})
    res = await run(store, src, s=SHORT)
    assert res.calls == 1 and res.stopped and not res.ok and store.pcr_saved_days() == set()


async def test_another_api_error_skips_only_that_request(store: ResearchStore) -> None:
    src = FakeAnalytics(pcr={date(2026, 11, 30): BrokerAPIError(500, None, "server"),
                             date(2026, 12, 1): pcr_data(26050.0)},
                        oi={date(2026, 11, 30): oi_data(1), date(2026, 12, 1): oi_data(2)})
    res = await run(store, src, s=SHORT)
    assert res.calls == 4 and len(res.errors) == 1 and not res.ok and res.stopped is None
    assert store.pcr_saved_days() == {date(2026, 12, 1)}


# --------------------------------------------------------------------------- #
# One-off import of the replies saved by hand
# --------------------------------------------------------------------------- #


def _reply(path: Path, kind: str, day: date, expiry: str, data: dict[str, Any], status: int = 200) -> None:
    params = {"instrument_key": KEY, "expiry": expiry, "date": day.isoformat()}
    rec = {"status": status, "path": f"/v2/market/{kind}", "params": params, "fetched_at": "2026-11-30T19:30:55",
           "body": {"status": "success", "data": data}}
    path.write_text(json.dumps(rec), encoding="utf-8")


def test_import_applies_the_same_checks_and_is_safe_to_run_again(tmp_path: Path, store: ResearchStore) -> None:
    raw = tmp_path / "history" / "raw"
    raw.mkdir(parents=True)
    nov27 = pcr_data(25600.0, jump=13.35, freeze_from="15:15")  # like the real 27 Nov: frozen, normal close
    _reply(raw / "pcr_1m_2026-11-27.json", "pcr", date(2026, 11, 27), "2026-12-01", nov27)
    _reply(raw / "oi_2026-11-27.json", "oi", date(2026, 11, 27), "2026-12-01", oi_data(1))
    _reply(raw / "pcr_1m_2026-11-30.json", "pcr", date(2026, 11, 30), "2026-12-01",
           pcr_data(25960.0, jump=179.0, freeze_from="15:15"))
    _reply(raw / "oi_2026-11-30.json", "oi", date(2026, 11, 30), "2026-12-01", oi_data(2))
    _reply(raw / "pcr_1m_2026-11-24.json", "pcr", HOLIDAY, "2026-11-25", pcr_data(25500.0))  # a holiday
    _reply(raw / "oi_2026-11-26.json", "oi", date(2026, 11, 26), "2026-12-01", {}, status=401)
    res = import_saved(store, tmp_path / "history", KEY, S, is_trading_day=is_trading_day)
    assert len(res.saved) == 4 and len(res.rejected) == 2
    assert any("not a trading day" in r for r in res.rejected) and any("not a usable" in r for r in res.rejected)
    kept = store.pcr_day(date(2026, 11, 27))
    assert kept is not None and kept["close"] == nov27["spot_closing_price"] and kept["close_flags"] == ""
    assert kept["close_notes"].startswith("FROZEN")
    nov30 = store.pcr_day(date(2026, 11, 30))
    assert nov30 is not None and nov30["close"] is None and nov30["source"] == "IMPORT"
    again = import_saved(store, tmp_path / "history", KEY, S, is_trading_day=is_trading_day)
    assert again.saved == [] and sum("already saved" in s for s in again.skipped) == 4


def test_a_malformed_saved_file_is_rejected_and_the_import_goes_on(tmp_path: Path, store: ResearchStore) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    good = pcr_data(25600.0)
    _reply(raw / "pcr_1m_2026-11-27.json", "pcr", date(2026, 11, 27), "2026-12-01", good)
    (raw / "pcr_1m_2026-11-26.json").write_text('{"status": 200, "params": {"instrument_k', encoding="utf-8")
    (raw / "oi_2026-11-26.json").write_text("[1, 2, 3]", encoding="utf-8")  # valid JSON, wrong shape
    (raw / "oi_2026-11-23.json").write_bytes(b"\xff\xfe\x00not utf-8")
    _reply(raw / "oi_2026-11-25.json", "oi", date(2026, 11, 25), "2026-13-01", oi_data(1))  # impossible expiry
    (raw / "pcr_1m_2026-11-20.json").write_text(json.dumps(  # params is a list, not a mapping
        {"status": 200, "params": [KEY], "body": {"data": good}}), encoding="utf-8")
    (raw / "pcr_1m_2026-13-45.json").write_text("{}", encoding="utf-8")  # matches the name pattern, not a date
    res = import_saved(store, tmp_path, KEY, S, is_trading_day=is_trading_day)  # must not raise
    assert len(res.saved) == 1 and res.saved[0].startswith("pcr 2026-11-27")
    assert len(res.rejected) == 6
    assert sum("unreadable or not a usable" in r for r in res.rejected) == 5
    assert any("pcr_1m_2026-13-45.json has no valid date" in r for r in res.rejected)
    assert store.pcr_saved_days() == {date(2026, 11, 27)} and store.oi_saved_days() == set()
    again = import_saved(store, tmp_path, KEY, S, is_trading_day=is_trading_day)
    assert again.saved == [] and len(again.rejected) == 6  # rejected files are tried again, never half-saved


def test_the_committed_research_yaml_holds_the_pcr_oi_settings() -> None:
    s = load_research_config().pcr_oi
    assert (s.lookback_days, s.max_calls, s.min_gap_seconds, s.bucket_interval) == (14, 12, 1.2, 1)
    assert s.complete_at == time(15, 40) and s.close_freeze_minutes == 10 and s.max_close_jump_pct == 0.25


# --------------------------------------------------------------------------- #
# Schema v9
# --------------------------------------------------------------------------- #


def test_a_v8_research_database_migrates_to_v9_and_keeps_its_rows(tmp_path: Path) -> None:
    path = tmp_path / "research.db"
    s = ResearchStore.open(path)
    s.record_observation("x", "1", "kept")
    with s.con:
        for t in ("pcr_minutes", "pcr_days", "oi_strikes", "oi_days"):
            s.con.execute(f"DROP TABLE {t}")
        s.con.execute("DELETE FROM schema_version")
        s.con.execute("INSERT INTO schema_version VALUES (8, '2026-11-30T19:00:00+05:30')")
    s.close()
    s = ResearchStore.open(path)
    assert SCHEMA_VERSION == 9
    assert s.con.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] == 9
    assert s.observation("x") == "1" and s.count("pcr_days") == 0 and s.count("oi_strikes") == 0
    s.close()


def test_the_schema_refuses_a_close_on_a_flagged_day(store: ResearchStore) -> None:
    import sqlite3

    day = {"session_date": "2026-11-30", "underlying_key": KEY, "expiry": "2026-12-01", "bucket_minutes": 1,
           "points": 1, "first_time": "09:15", "last_time": "15:40", "day_pcr": 1.0, "api_close": 26150.55,
           "close": 26150.55, "close_flags": "JUMP", "close_notes": "", "frozen_minutes": 15, "close_jump": 179.0,
           "source": "API", "fetched_at": None}
    with pytest.raises(sqlite3.IntegrityError):
        store.save_pcr_day(day, [])


# --------------------------------------------------------------------------- #
# Upstox REST (mocked transport) and the read-only wrapper
# --------------------------------------------------------------------------- #


async def test_rest_pcr_and_oi_requests() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return ok(pcr_data(26000.0) if req.url.path == "/v2/market/pcr" else oi_data(1))

    h = Harness(handler, token_type=UpstoxTokenType.ANALYTICS)  # an analytics token may call /v2/market/
    pcr = await h.client.get_market_pcr(KEY, date(2026, 12, 1), date(2026, 11, 30))
    oi = await h.client.get_market_oi(KEY, date(2026, 12, 1), date(2026, 11, 30))
    assert len(pcr["insights"]) == 386 and len(oi["call_put_oi_data_list"]) == 10
    p, o = h.requests
    assert p.method == "GET" and p.url.path == "/v2/market/pcr"
    assert dict(p.url.params) == {"instrument_key": KEY, "expiry": "2026-12-01", "date": "2026-11-30",
                                  "bucket_interval": "1"}
    assert o.url.path == "/v2/market/oi" and "bucket_interval" not in o.url.params


async def test_rest_analytics_calls_are_never_retried() -> None:
    h = Harness(lambda r: err(429, "UDAPI10005", "too many"))
    with pytest.raises(RateLimitError):
        await h.client.get_market_pcr(KEY, date(2026, 12, 1), date(2026, 11, 30))
    h5 = Harness(lambda r: err(503, "X", "down"))
    with pytest.raises(BrokerAPIError):
        await h5.client.get_market_oi(KEY, date(2026, 12, 1), date(2026, 11, 30))
    assert len(h.requests) == 1 and len(h5.requests) == 1


def test_the_analytics_wrapper_exposes_only_pcr_and_oi() -> None:
    public = {n for n in dir(ReadOnlyAnalyticsSource) if not n.startswith("_")}
    assert public == {"get_market_pcr", "get_market_oi"}


def test_pcr_oi_is_a_network_command_never_allowed_in_session() -> None:
    from research.__main__ import NETWORK_COMMANDS, SESSION_ALLOWED_COMMANDS

    assert "pcr-oi" in NETWORK_COMMANDS and "pcr-oi" not in SESSION_ALLOWED_COMMANDS
    assert "pcr-oi-import" not in NETWORK_COMMANDS
