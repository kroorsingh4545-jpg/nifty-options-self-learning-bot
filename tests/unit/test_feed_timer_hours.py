"""The 'feed down > 30 s' timer fires the kill switch only during market hours (fix/feed-timer-hours).

22 Dec 2026: Upstox closed the market-data socket at 15:35:39, the reconnect took 53 s and the timer fired a
persistent WEBSOCKET_DISCONNECT kill at 15:36. The timer now uses the same market-hours check as the 30 s
no-data check (``MarketSession.is_open``): outside market hours or on a holiday it logs a warning instead.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime

import pytest

from core.clock import IST
from risk.kill_switch import KillReason
from tests.stack_harness import Harness

GRACE = 0.05  # seconds: the configured 30 s, shortened for the test


def harness(now: datetime) -> Harness:
    h = Harness(now)
    h.s.risk._ks_cfg = h.cfg.risk.kill_switch.model_copy(update={"websocket_disconnect_grace_seconds": GRACE})
    return h


def drop(h: Harness) -> None:
    h.s.risk.on_stream_state("market_data", "CONNECTED", "RECONNECTING")


async def wait_out() -> None:
    await asyncio.sleep(GRACE + 0.06)


async def test_fires_at_10_on_a_trading_day() -> None:
    h = harness(datetime(2026, 12, 22, 10, 0, tzinfo=IST))  # Tuesday, an NSE trading day
    drop(h)
    await wait_out()
    ev = h.s.kill_switch.global_event
    assert ev is not None and ev.reason is KillReason.WEBSOCKET_DISCONNECT and not ev.day_scoped
    assert "market_data websocket down for more than 0s" in ev.message  # the unchanged message
    await h.settle()


@pytest.mark.parametrize("when", [
    datetime(2026, 12, 22, 15, 36, 9, tzinfo=IST),   # the 22 Dec case: after Upstox closed the feed
    datetime(2026, 12, 22, 15, 30, 0, tzinfo=IST),   # at the close
    datetime(2026, 12, 22, 9, 14, 0, tzinfo=IST),    # before 09:15
    datetime(2026, 12, 22, 2, 0, 0, tzinfo=IST),     # night
    datetime(2026, 11, 10, 11, 0, 0, tzinfo=IST),    # NSE holiday (Diwali - Balipratipada), a Tuesday
    datetime(2026, 12, 25, 11, 0, 0, tzinfo=IST),    # NSE holiday (Christmas)
    datetime(2026, 12, 26, 11, 0, 0, tzinfo=IST),    # Saturday
])
async def test_does_not_fire_outside_market_hours_or_on_a_holiday(when: datetime,
                                                                   caplog: pytest.LogCaptureFixture) -> None:
    h = harness(when)
    assert not h.cfg.settings.market_session.is_open(when)
    with caplog.at_level(logging.WARNING):
        drop(h)
        await wait_out()
    assert not h.s.kill_switch.active
    warned = [r for r in caplog.records if "websocket down outside market hours" in r.getMessage()]
    assert warned and warned[0].levelno == logging.WARNING  # logged, below the ERROR alert level
    assert h.s.risk._ws_timer is None  # a later drop starts a new timer


async def test_the_check_is_made_when_the_grace_runs_out() -> None:
    """A drop at 09:14:50 still down after the open is a market-hours outage: it fires. A drop at 15:29:50 that
    is only 30 s old after the close does not (no-data check: same rule)."""
    h = harness(datetime(2026, 12, 22, 9, 14, 50, tzinfo=IST))
    drop(h)
    h.wall.now = datetime(2026, 12, 22, 9, 15, 20, tzinfo=IST)
    await wait_out()
    assert h.s.kill_switch.active
    await h.settle()
    h2 = harness(datetime(2026, 12, 22, 15, 29, 50, tzinfo=IST))
    drop(h2)
    h2.wall.now = datetime(2026, 12, 22, 15, 30, 20, tzinfo=IST)
    await wait_out()
    assert not h2.s.kill_switch.active


async def test_after_an_off_hours_drop_the_next_market_hours_drop_still_fires() -> None:
    h = harness(datetime(2026, 12, 22, 15, 36, 0, tzinfo=IST))
    drop(h)
    await wait_out()
    assert not h.s.kill_switch.active
    h.s.risk.on_stream_state("market_data", "RECONNECTING", "CONNECTED")
    h.wall.now = datetime(2026, 12, 23, 10, 0, tzinfo=IST)  # next trading morning
    drop(h)
    await wait_out()
    ev = h.s.kill_switch.global_event
    assert ev is not None and ev.reason is KillReason.WEBSOCKET_DISCONNECT
    await h.settle()


async def test_a_reconnect_in_time_still_cancels_the_timer_during_market_hours() -> None:
    h = harness(datetime(2026, 12, 22, 10, 0, tzinfo=IST))
    drop(h)
    h.s.risk.on_stream_state("market_data", "RECONNECTING", "CONNECTED")
    await wait_out()
    assert not h.s.kill_switch.active


async def test_reconnects_exhausted_and_auth_failure_still_kill_after_the_close() -> None:
    """Only the grace timer is market-hours gated: FAILED and AUTH_FAILED are unchanged."""
    h = harness(datetime(2026, 12, 22, 15, 40, tzinfo=IST))
    h.s.risk.on_stream_state("market_data", "RECONNECTING", "FAILED")
    ev = h.s.kill_switch.global_event
    assert ev is not None and ev.reason is KillReason.WEBSOCKET_DISCONNECT and "reconnects exhausted" in ev.message
    await h.settle()
    h2 = harness(datetime(2026, 12, 25, 11, 0, tzinfo=IST))
    h2.s.risk.on_stream_state("market_data", "CONNECTING", "AUTH_FAILED")
    ev2 = h2.s.kill_switch.global_event
    assert ev2 is not None and ev2.reason is KillReason.AUTH_FAILURE
    await h2.settle()


async def test_the_configured_grace_is_still_30_seconds() -> None:
    h = Harness(datetime(2026, 12, 22, 10, 0, tzinfo=IST))
    assert h.cfg.risk.kill_switch.websocket_disconnect_grace_seconds == 30
