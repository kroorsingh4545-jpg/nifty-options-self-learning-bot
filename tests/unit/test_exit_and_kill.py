"""Round 2 of the 9 Dec 2026 feed-outage fixes (exit + kill switch).

a) PAPER kill-switch flatten without a fresh price: the exit stays PENDING,
   the protective stop stays in place, the exit is sent on the first fresh
   price (never more than is held), given up at square-off end.
b) Telegram "Exit <symbol>" buttons on the EXIT FAILED alert and on the feed
   recovery message: authorised chat only, confirm tap, PAPER only.
c) Kill switch when the feed is CONNECTED (or keeps reconnecting) but no fresh
   market data arrives for 30 s during market hours; not outside hours, not on
   holidays or weekends.
d) WARNING log + alert when the silence watchdog is off because Upstox
   market-status names are unknown.

Market data is SYNTHETIC (tests only). No test talks to Upstox or Telegram.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from broker.proto import MarketDataFeedV3_pb2 as pb
from broker.upstox_mapping import KNOWN_MARKET_STATUSES, decode_feed_response
from broker.upstox_websocket import MarketDataStream
from core.clock import IST
from core.enums import (
    ControlCommandStatus,
    ControlCommandType,
    OrderPurpose,
    OrderSide,
    OrderStatus,
    OrderType,
    RiskSeverity,
    TradeStatus,
    TradingMode,
)
from data.storage.database import Database
from monitoring.alerts import Alert, AlertKind, FanoutAlertSink
from monitoring.telegram import TelegramAlertSink
from risk.kill_switch import KillReason
from risk.stop_loss_manager import ExitReason
from runtime.paper import RiskHooks, upstox_connections
from runtime.telegram_menu import EXIT_OFFER_MIN_SECONDS, PAPER_ONLY
from tests.fakes import FakeAuthorizer, FakeConnector, FakeWallClock, feed_market_info
from tests.paper_support import FakeConnections, paper_cfg, session
from tests.stack_harness import CE, Harness, at
from tests.synthetic import tick as synthetic_tick
from tests.unit.test_bot_integration import Sim
from tests.unit.test_control_plane import Wall, enqueue, run, traded_sim
from tests.unit.test_telegram_menu import CHAT, OTHER_CHAT, TOKEN, Rig, buttons, telegram_commands


def orders_of(h: Harness, trade_uid: str) -> list[Any]:
    return h.repos.orders.list_for_trade(trade_uid)


def stops(h: Harness, trade_uid: str) -> list[Any]:
    return [o for o in orders_of(h, trade_uid) if o.purpose is OrderPurpose.STOP_LOSS]


def market_sells(h: Harness, trade_uid: str) -> list[Any]:
    return [o for o in orders_of(h, trade_uid) if o.side is OrderSide.SELL and o.order_type is OrderType.MARKET]


async def stale_kill(h: Harness, kill_at: datetime | None = None,
                     reason: KillReason = KillReason.WEBSOCKET_DISCONNECT) -> Any:
    t = await h.enter()  # 10:00, inside the entry window
    (stop,) = [o for o in stops(h, t.trade_uid) if o.status is OrderStatus.OPEN]
    if kill_at is None:
        h.wall.advance(seconds=60)  # every quote is now stale: a MARKET exit would be refused
    else:
        h.wall.now = kill_at
    h.s.kill_switch.trigger(reason, "market data WebSocket down for 30s")
    await h.settle()
    return t, stop


# --------------------------------------------------------------------------- #
# a) Deferred kill-switch exit (PAPER)
# --------------------------------------------------------------------------- #
async def test_kill_without_fresh_price_keeps_the_stop_and_leaves_the_exit_pending() -> None:
    h = Harness()
    t, stop = await stale_kill(h)
    assert t.status is TradeStatus.OPEN and t.open_qty == 75
    assert t.deferred_exit is ExitReason.KILL_SWITCH
    # the SAME protective SL-M is still working: it was never cancelled
    rec = h.s.orders.get(stop.client_order_id)
    assert rec is not None and rec.status is OrderStatus.OPEN and t.protective_order_id == stop.client_order_id
    assert market_sells(h, t.trade_uid) == []  # no doomed exit was sent (no rejection, no EXIT FAILED)
    titles = [a.title for a in h.s.alerts.alerts]
    assert "Kill-switch exit PENDING" in titles
    assert "EXIT FAILED" not in titles and "Kill-switch flatten incomplete" not in titles
    pending = next(a for a in h.s.alerts.alerts if a.title == "Kill-switch exit PENDING")
    assert pending.severity is RiskSeverity.CRITICAL and CE.trading_symbol in pending.message
    assert h.s.kill_switch.global_event is not None  # the kill itself is unchanged
    assert h.s.kill_switch.global_event.reason is KillReason.WEBSOCKET_DISCONNECT


async def test_deferred_exit_is_sent_on_the_first_fresh_price() -> None:
    h = Harness()
    t, stop = await stale_kill(h)
    h.wall.advance(seconds=5)
    h.tick(CE.instrument_key, 104.0)  # first fresh price after the reconnect, above the stop
    await h.settle()
    assert t.status is TradeStatus.CLOSED and t.open_qty == 0 and t.deferred_exit is None
    rec = h.repos.trades.get(t.trade_uid)
    assert rec is not None and rec.exit_reason == "KILL_SWITCH"
    old = h.s.orders.get(stop.client_order_id)
    assert old is not None and old.status is OrderStatus.CANCELLED  # stop released only now, then the exit
    sold = sum(o.filled_quantity for o in orders_of(h, t.trade_uid) if o.side is OrderSide.SELL)
    assert sold == 75  # exactly what was held
    assert all(p.quantity == 0 for p in await h.broker.get_positions())  # flat, never short


async def test_stop_hit_by_the_first_fresh_price_never_oversells() -> None:
    h = Harness()
    t, stop = await stale_kill(h)
    h.wall.advance(seconds=5)
    h.tick(CE.instrument_key, t.stop - 5)  # the resting stop triggers on this same tick
    await h.settle()
    assert t.status is TradeStatus.CLOSED
    sold = sum(o.filled_quantity for o in orders_of(h, t.trade_uid) if o.side is OrderSide.SELL)
    assert sold == 75
    assert all(p.quantity == 0 for p in await h.broker.get_positions())  # not -75
    filled_stop = h.s.orders.get(stop.client_order_id)
    assert filled_stop is not None and filled_stop.status is OrderStatus.COMPLETE


async def test_kill_with_a_fresh_price_exits_at_once_as_before() -> None:
    h = Harness()
    t = await h.enter()
    h.s.kill_switch.trigger(KillReason.WEBSOCKET_DISCONNECT, "down")
    await h.settle()
    assert t.status is TradeStatus.CLOSED and t.deferred_exit is None
    assert "Kill-switch exit PENDING" not in [a.title for a in h.s.alerts.alerts]


async def test_missing_stop_is_placed_again_for_a_pending_exit() -> None:
    h = Harness()
    t = await h.enter()
    assert t.protective_order_id is not None
    await h.s.orders.cancel(t.protective_order_id)  # e.g. lost earlier
    await h.settle()
    assert t.protective_order_id is None
    h.wall.advance(seconds=60)
    h.s.kill_switch.trigger(KillReason.WEBSOCKET_DISCONNECT, "down")
    await h.settle()
    assert t.deferred_exit is ExitReason.KILL_SWITCH
    working = [o for o in stops(h, t.trade_uid) if o.status is OrderStatus.OPEN]
    assert len(working) == 1 and working[0].quantity == 75 and working[0].trigger_price == t.stop


async def test_pending_exit_waits_through_square_off_and_is_given_up_at_its_end() -> None:
    h = Harness()
    t, stop = await stale_kill(h, at(14, 0))
    h.wall.now = at(15, 10)  # square-off, still no price
    await h.s.square_off.check()
    await h.settle()
    assert t.status is TradeStatus.OPEN and t.deferred_exit is ExitReason.KILL_SWITCH
    working = [o for o in stops(h, t.trade_uid) if o.status is OrderStatus.OPEN]
    assert len(working) == 1  # still protected
    assert market_sells(h, t.trade_uid) == []
    h.wall.now = at(15, 20)  # square-off end: give up, the existing escalation applies
    await h.s.square_off.check()
    await h.settle()
    assert t.deferred_exit is None and h.s.positions.deferred_exits() == []
    assert any(a.title == "SQUARE-OFF INCOMPLETE" for a in h.s.alerts.alerts)
    h.wall.now = at(15, 21)
    h.tick(CE.instrument_key, 104.0)  # a late price no longer sends the given-up exit
    await h.settle()
    assert t.status is TradeStatus.OPEN and market_sells(h, t.trade_uid) == []


async def test_pending_exit_inside_square_off_exits_on_the_first_fresh_price() -> None:
    h = Harness()
    t, _ = await stale_kill(h, at(14, 0))
    h.wall.now = at(15, 12)
    await h.s.square_off.check()
    h.tick(CE.instrument_key, 104.0)
    await h.settle()
    assert t.status is TradeStatus.CLOSED
    await h.s.square_off.check()
    assert h.s.square_off.completed_for == at(15, 12).date()


async def test_strategy_scoped_kill_defers_only_its_own_trade() -> None:
    h = Harness()
    t = await h.enter("orb_options")
    h.wall.advance(seconds=60)
    h.s.kill_switch.trigger(KillReason.MANUAL, "ops", strategy_id="orb_options")
    await h.settle()
    assert t.deferred_exit is ExitReason.KILL_SWITCH and t.status is TradeStatus.OPEN
    assert h.s.positions.deferred_exits("vwap_ema") == []


async def test_after_a_restart_a_pending_exit_keeps_its_restored_stop_but_is_not_sent(tmp_path: Path) -> None:
    """Documented limit: a pending (deferred) exit lives in memory only. After
    a restart the position keeps its restored protective stop and the kill
    switch stays active, but there is NO automatic exit on the first fresh
    price: a human exits it (dashboard / Telegram) or the stop / square-off
    escalation handles it."""
    path = tmp_path / "paper.db"
    sim = await traded_sim(path)
    (trade,) = sim.bot.stack.positions.open_trades()
    stop_id = trade.protective_order_id
    assert stop_id is not None
    sim.wall.advance(seconds=60)  # quotes stale
    sim.bot.stack.kill_switch.trigger(KillReason.WEBSOCKET_DISCONNECT, "market data WebSocket down for 30s")
    await sim.bot.settle()
    assert trade.deferred_exit is ExitReason.KILL_SWITCH and trade.protective_order_id == stop_id
    restart_at = sim.wall.now + timedelta(minutes=5)
    sim.db.close()

    # --- process restarts ---
    sim2 = Sim(restart_at, db=Database(path))
    sim2.bot.control._wall = Wall(restart_at)
    await sim2.bot.prepare()
    restored = sim2.bot.stack.positions.trades[trade.trade_uid]
    assert restored.status is TradeStatus.OPEN and restored.open_qty == trade.open_qty
    assert restored.deferred_exit is None  # not persisted: no automatic exit after a restart
    assert restored.protective_order_id == stop_id  # the same stop, restored ...
    rec = sim2.repos.orders.get(stop_id)
    assert rec is not None and rec.status is OrderStatus.OPEN and rec.trigger_price == restored.stop
    book = {o.client_order_id: o for o in await sim2.broker.get_orders()}
    assert book[stop_id].status is OrderStatus.OPEN  # ... and working at the paper broker
    ks = sim2.bot.stack.kill_switch
    assert ks.global_event is not None and ks.global_event.reason is KillReason.WEBSOCKET_DISCONNECT

    def market_sells2() -> list[Any]:
        return [o for o in sim2.repos.orders.list_for_trade(trade.trade_uid)
                if o.side is OrderSide.SELL and o.order_type is OrderType.MARKET]

    key = restored.instrument.instrument_key
    sim2.wall.now = restart_at + timedelta(seconds=5)
    sim2.md.on_tick(synthetic_tick(key, restored.stop + 10, sim2.wall.now))  # first fresh price, above the stop
    await sim2.bot.settle()
    assert restored.status is TradeStatus.OPEN and market_sells2() == []  # no automatic exit
    sim2.wall.now = restart_at + timedelta(seconds=10)
    sim2.md.on_tick(synthetic_tick(key, restored.stop - 5, sim2.wall.now))  # the restored stop still protects
    await sim2.bot.settle()
    closed = sim2.repos.trades.get(trade.trade_uid)
    assert closed is not None and closed.status is TradeStatus.CLOSED
    sells = [o for o in sim2.repos.orders.list_for_trade(trade.trade_uid) if o.side is OrderSide.SELL]
    assert sum(o.filled_quantity for o in sells) == trade.filled_qty  # never more than held
    filled_stop = sim2.repos.orders.get(stop_id)
    assert filled_stop is not None and filled_stop.status is OrderStatus.COMPLETE
    sim2.db.close()


async def test_live_mode_never_defers_an_exit() -> None:
    h = Harness()
    t = await h.enter()
    assert h.s.positions.exit_price_ready is not None  # PAPER stack: wired to the paper broker
    h.wall.advance(seconds=60)
    assert not h.s.positions.price_ready(t)
    h.s.positions.mode = TradingMode.LIVE  # what the check sees in a LIVE stack
    assert h.s.positions.price_ready(t)
    h.s.positions.mode = TradingMode.PAPER
    h.s.positions.exit_price_ready = None  # a stack without the paper broker hook (LIVE)
    h.s.kill_switch.trigger(KillReason.WEBSOCKET_DISCONNECT, "down")
    await h.settle()
    assert t.deferred_exit is None
    assert any(a.title == "EXIT FAILED" for a in h.s.alerts.alerts)  # unchanged behaviour without the hook


# --------------------------------------------------------------------------- #
# b) Telegram exit buttons
# --------------------------------------------------------------------------- #
@pytest.fixture
async def rig(tmp_path: Path) -> Rig:
    sim = await traded_sim()
    r = Rig(sim, tmp_path)
    await r.publish()
    return r


async def stale_kill_sim(rig: Rig) -> Any:
    sim = rig.sim
    (trade,) = sim.bot.stack.positions.open_trades()
    sim.wall.advance(seconds=60)  # quotes stale: the kill-switch exit waits (a)
    sim.bot.stack.kill_switch.trigger(KillReason.WEBSOCKET_DISCONNECT, "market data WebSocket down for 30s")
    await sim.bot.settle()
    assert trade.status is TradeStatus.OPEN and trade.deferred_exit is ExitReason.KILL_SWITCH
    return trade


def exit_failed(msg: str = "could not exit 75 x NIFTY for orb_options") -> Alert:
    return Alert(RiskSeverity.CRITICAL, "EXIT FAILED", msg, strategy_id="orb_options")


async def test_exit_failed_alert_is_followed_by_exit_buttons_that_need_a_confirm(rig: Rig) -> None:
    sim = rig.sim
    (trade,) = sim.bot.stack.positions.open_trades()
    await rig.menu.start()
    try:
        notify = sim.bot.stack.notify
        assert isinstance(notify, FanoutAlertSink) and rig.menu in notify.sinks
        notify.send(exit_failed())
        await rig.menu.wait_idle()
        msg = rig.tg.last
        assert msg["text"].startswith("EXIT FAILED: could not exit") and "confirm" in msg["text"]
        choices = [b for b in buttons(msg) if b.startswith("x:")]
        assert len(choices) == 1
        assert any(trade.instrument.trading_symbol in b["text"] for row in msg["reply_markup"]["inline_keyboard"]
                   for b in row)
        await rig.press(choices[0])
        assert "Are you sure?" in rig.tg.last["text"]  # a confirm tap is required
        assert sim.repos.commands.pending() == [] and trade.status is TradeStatus.OPEN
        await rig.confirm_last()
        await rig.run_queue()
        rec = sim.repos.trades.get(trade.trade_uid)
        assert rec is not None and rec.status is TradeStatus.CLOSED and rec.exit_reason == "MANUAL"
        sells = [o for o in sim.repos.orders.list_for_trade(trade.trade_uid) if o.side is OrderSide.SELL]
        assert sum(o.filled_quantity for o in sells) == rec.quantity  # never more than held
        (cmd,) = [c for c in telegram_commands(sim) if c.command is ControlCommandType.EXIT_POSITION]
        assert cmd.status is ControlCommandStatus.DONE and cmd.target == trade.trade_uid
    finally:
        await rig.menu.aclose()
    assert rig.menu not in notify.sinks


async def test_exit_offer_ignores_other_alerts_and_is_rate_limited(rig: Rig) -> None:
    rig.menu.send(Alert(RiskSeverity.CRITICAL, "Kill switch triggered (GLOBAL)", "x"))
    rig.menu.send(Alert(RiskSeverity.WARNING, "Order rejected", "x"))
    await rig.menu.wait_idle()
    assert rig.tg.sent == []
    rig.menu.send(exit_failed())
    rig.menu.send(exit_failed())  # same burst: one offer
    await rig.menu.wait_idle()
    assert len(rig.tg.sent) == 1
    rig.clock.t += EXIT_OFFER_MIN_SECONDS + 1
    rig.menu.send(exit_failed())
    await rig.menu.wait_idle()
    assert len(rig.tg.sent) == 2


async def test_no_exit_offer_without_open_positions(rig: Rig) -> None:
    (trade,) = rig.sim.bot.stack.positions.open_trades()
    await rig.sim.bot.stack.positions.exit_trade(trade.trade_uid, ExitReason.MANUAL)
    await rig.sim.bot.settle()
    assert not await rig.menu.offer_exits(exit_failed())
    assert rig.tg.sent == []


async def test_recovery_message_says_exit_first_then_reset_with_exit_buttons(rig: Rig) -> None:
    trade = await stale_kill_sim(rig)
    await rig.stable_feed()
    assert await rig.menu.check_recovery()
    msg = rig.tg.last
    assert "Exit first, then Reset" in msg["text"] and "Positions: 1" in msg["text"]
    data = buttons(msg)
    assert "c:reset" in data and len([b for b in data if b.startswith("x:")]) == 1
    await rig.press(next(b for b in data if b.startswith("x:")))
    assert "Are you sure?" in rig.tg.last["text"] and trade.instrument.trading_symbol in rig.tg.last["text"]
    assert rig.sim.bot.stack.kill_switch.active and rig.sim.repos.commands.pending() == []  # nothing yet


async def test_recovery_message_without_positions_is_unchanged(rig: Rig) -> None:
    rig.sim.bot.stack.kill_switch.trigger(KillReason.WEBSOCKET_DISCONNECT, "down")  # fresh: exits at once
    await rig.sim.bot.settle()
    assert rig.sim.bot.stack.positions.open_trade_count() == 0
    await rig.stable_feed()
    assert await rig.menu.check_recovery()
    assert rig.tg.last["text"] == "Feed is back and stable. Positions: 0. Tap Reset to resume"
    assert not [b for b in buttons(rig.tg.last) if b.startswith("x:")]


async def test_exit_buttons_answer_only_the_authorised_chat(rig: Rig) -> None:
    rig.menu.send(exit_failed())
    await rig.menu.wait_idle()
    choice = next(b for b in buttons(rig.tg.last) if b.startswith("x:"))
    n = len(rig.tg.sent)
    await rig.press(choice, chat=OTHER_CHAT)
    assert len(rig.tg.sent) == n and rig.menu.ignored == 1  # ignored silently
    await rig.press(choice)  # the reference is still unused by the stranger
    yes = [b for b in buttons(rig.tg.last) if b.startswith("y:")]
    await rig.press(yes[0], chat=OTHER_CHAT)
    assert rig.sim.repos.commands.pending() == []


async def test_exit_buttons_are_paper_only(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    sim = rig.sim
    rig.menu.send(exit_failed())
    await rig.menu.wait_idle()
    early = next(b for b in buttons(rig.tg.last) if b.startswith("x:"))  # offered while PAPER
    monkeypatch.setattr(sim.bot.repos, "mode", TradingMode.LIVE)  # what a non-PAPER bot would show
    assert not rig.menu.paper_exits() and rig.menu.exit_buttons() == []
    rig.clock.t += EXIT_OFFER_MIN_SECONDS + 1
    n = len(rig.tg.sent)
    rig.menu.send(exit_failed())
    await rig.menu.wait_idle()
    assert len(rig.tg.sent) == n  # no offer
    await rig.press(early)
    assert rig.tg.last["text"] == PAPER_ONLY
    await rig.press("c:exit")
    assert rig.tg.last["text"] == PAPER_ONLY
    assert sim.repos.commands.pending() == []
    # defence in depth: a Telegram exit that reaches the control plane outside PAPER is refused
    (trade,) = sim.bot.stack.positions.open_trades()
    cid = enqueue(sim, ControlCommandType.EXIT_POSITION, target=trade.trade_uid, payload={"source": "telegram"})
    rec = await run(sim, cid)
    assert rec.status is ControlCommandStatus.REJECTED and "PAPER-only" in (rec.result_message or "")
    assert trade.status is TradeStatus.OPEN


async def test_a_paper_confirmation_is_refused_if_the_mode_changed_before_yes(
        rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    await rig.press("c:exit")
    await rig.press(next(b for b in buttons(rig.tg.last) if b.startswith("x:")))
    yes = next(b for b in buttons(rig.tg.last) if b.startswith("y:"))
    monkeypatch.setattr(rig.sim.bot.repos, "mode", TradingMode.LIVE)
    await rig.press(yes)
    assert rig.tg.last["text"] == PAPER_ONLY and rig.sim.repos.commands.pending() == []


async def test_dashboard_exit_is_not_restricted_by_the_telegram_paper_check(tmp_path: Path) -> None:
    sim = await traded_sim()
    (trade,) = sim.bot.stack.positions.open_trades()
    cid = enqueue(sim, ControlCommandType.EXIT_POSITION, target=trade.trade_uid, payload={"source": "dashboard"})
    rec = await run(sim, cid)
    assert rec.status is ControlCommandStatus.DONE


# --------------------------------------------------------------------------- #
# c) Silent but connected feed during market hours
# --------------------------------------------------------------------------- #
def connect(h: Harness) -> None:
    h.s.risk.on_stream_state("market_data", "CONNECTING", "CONNECTED")


async def test_connected_feed_without_fresh_data_for_30s_fires_the_kill_switch() -> None:
    h = Harness(at(11, 0))
    connect(h)
    h.tick(CE.instrument_key, 100.0)
    h.wall.advance(seconds=30)
    assert not h.s.risk.check_market_data_silence()  # exactly 30 s: not yet
    h.wall.advance(seconds=1)
    assert h.s.risk.check_market_data_silence()
    ev = h.s.kill_switch.global_event
    assert ev is not None and ev.reason is KillReason.WEBSOCKET_DISCONNECT and not ev.day_scoped
    assert "feed CONNECTED but no fresh tick for 31s during market hours" in ev.message
    assert not h.s.risk.check_market_data_silence()  # once
    await h.settle()


async def test_fresh_ticks_keep_the_silence_kill_away() -> None:
    h = Harness(at(11, 0))
    connect(h)
    for _ in range(10):
        h.tick(CE.instrument_key, 100.0)
        h.wall.advance(seconds=20)
        assert not h.s.risk.check_market_data_silence()
    assert not h.s.kill_switch.active


async def test_snapshot_prices_are_not_fresh_market_data() -> None:
    from core.models import Tick

    h = Harness(at(11, 0))
    connect(h)
    h.tick(CE.instrument_key, 100.0)
    for _ in range(4):
        h.wall.advance(seconds=10)
        h.md.on_tick(Tick(instrument_key=CE.instrument_key, ltp=100.0, exchange_time=h.wall.now,
                          received_at=h.wall.now, is_snapshot=True))
    assert h.s.risk.check_market_data_silence()


async def test_a_feed_that_keeps_reconnecting_does_not_reset_the_30s() -> None:
    h = Harness(at(11, 0))
    connect(h)
    h.tick(CE.instrument_key, 100.0)
    for _ in range(3):  # 9 Dec 2026: silence drop every ~14 s, reconnect, still no data
        h.wall.advance(seconds=12)
        h.s.risk.on_stream_state("market_data", "CONNECTED", "RECONNECTING")
        h.wall.advance(seconds=2)
        h.s.risk.on_stream_state("market_data", "RECONNECTING", "CONNECTED")
        h.s.risk.check_market_data_silence()
    ev = h.s.kill_switch.global_event
    assert ev is not None and ev.reason is KillReason.WEBSOCKET_DISCONNECT and "no fresh tick" in ev.message
    await h.settle()


async def test_silence_counts_while_reconnecting_too() -> None:
    h = Harness(at(11, 0))
    connect(h)
    h.tick(CE.instrument_key, 100.0)
    h.s.risk.on_stream_state("market_data", "CONNECTED", "RECONNECTING")
    h.wall.advance(seconds=31)
    assert h.s.risk.check_market_data_silence()
    ev = h.s.kill_switch.global_event
    assert ev is not None and "feed RECONNECTING" in ev.message
    await h.settle()


@pytest.mark.parametrize("when", [
    datetime(2026, 11, 3, 9, 14, 59, tzinfo=IST),   # before the open
    datetime(2026, 11, 3, 15, 30, 0, tzinfo=IST),   # at / after the close
    datetime(2026, 11, 3, 20, 0, 0, tzinfo=IST),    # night
    datetime(2026, 11, 7, 11, 0, 0, tzinfo=IST),    # Saturday
    datetime(2026, 11, 8, 11, 0, 0, tzinfo=IST),    # Sunday
    datetime(2026, 11, 10, 11, 0, 0, tzinfo=IST),   # NSE holiday (Diwali - Balipratipada)
])
async def test_no_silence_kill_outside_market_hours_or_on_holidays(when: datetime) -> None:
    h = Harness(when - timedelta(minutes=10))
    connect(h)
    h.tick(CE.instrument_key, 100.0)
    h.wall.now = when
    assert not h.s.risk.check_market_data_silence()
    h.wall.advance(seconds=1)
    if not h.cfg.settings.market_session.is_open(h.wall.now):
        assert not h.s.risk.check_market_data_silence()
    assert not h.s.kill_switch.active


async def test_silence_is_measured_from_the_market_open() -> None:
    h = Harness(at(15, 29, 50))
    connect(h)
    h.tick(CE.instrument_key, 100.0)  # yesterday-like: the last tick before the close
    h.wall.now = datetime(2026, 11, 4, 9, 15, 20, tzinfo=IST)  # next morning, no tick yet
    assert not h.s.risk.check_market_data_silence()
    h.wall.now = datetime(2026, 11, 4, 9, 15, 31, tzinfo=IST)
    assert h.s.risk.check_market_data_silence()
    await h.settle()


async def test_no_silence_kill_before_the_feed_ever_connected() -> None:
    h = Harness(at(11, 0))
    h.wall.advance(seconds=300)  # start-up: history backfill, feed not started yet
    assert not h.s.risk.check_market_data_silence()
    connect(h)  # counted from the first connection
    h.wall.advance(seconds=20)
    assert not h.s.risk.check_market_data_silence()
    h.wall.advance(seconds=11)
    assert h.s.risk.check_market_data_silence()
    await h.settle()


async def test_a_daily_loss_kill_is_escalated_by_a_silent_feed() -> None:
    h = Harness(at(11, 0))
    connect(h)
    h.tick(CE.instrument_key, 100.0)
    h.s.kill_switch.trigger(KillReason.GLOBAL_DAILY_LOSS, "limit")
    await h.settle()
    h.wall.advance(seconds=31)
    assert h.s.risk.check_market_data_silence()
    ev = h.s.kill_switch.global_event
    assert ev is not None and ev.reason is KillReason.WEBSOCKET_DISCONNECT  # survives the day roll-over now
    await h.settle()


async def test_the_disconnect_grace_timer_is_unchanged() -> None:
    h = Harness(at(11, 0))
    assert h.cfg.risk.kill_switch.websocket_disconnect_grace_seconds == 30


# --------------------------------------------------------------------------- #
# d) Watchdog off because market-status names are unknown
# --------------------------------------------------------------------------- #
def market_stream() -> MarketDataStream:
    return MarketDataStream(authorize=FakeAuthorizer().authorize_market_feed, connector=FakeConnector())


def test_an_unknown_status_number_no_longer_breaks_the_market_info_message() -> None:
    _, _, segments = decode_feed_response(feed_market_info({"NSE_INDEX": pb.NORMAL_OPEN, "NSE_FO": 99}))
    assert segments == {"NSE_INDEX": "NORMAL_OPEN", "NSE_FO": "UNKNOWN_99"}
    assert "NORMAL_OPEN" in KNOWN_MARKET_STATUSES and "UNKNOWN_99" not in KNOWN_MARKET_STATUSES


async def test_unknown_segment_names_log_a_warning_and_notify_once(caplog: pytest.LogCaptureFixture) -> None:
    s = market_stream()
    await s.subscribe(["NSE_FO|1"], "full")
    seen: list[str | None] = []
    s.add_status_problem_listener(seen.append)
    with caplog.at_level(logging.WARNING, logger="broker.upstox_websocket"):
        await s.handle_message(feed_market_info({"NSE_IDX": pb.NORMAL_OPEN, "NSE_FNO": pb.NORMAL_OPEN}))
        await s.handle_message(feed_market_info({"NSE_IDX": pb.NORMAL_OPEN, "NSE_FNO": pb.NORMAL_OPEN}))
    assert not s.silence_watch_active()
    assert len(seen) == 1 and seen[0] is not None and "NSE_INDEX, NSE_FO" in seen[0] and "NSE_FNO" in seen[0]
    warns = [r for r in caplog.records if r.levelno == logging.WARNING
             and r.getMessage() == "market-data silence watchdog OFF: Upstox market-status names unknown"]
    assert len(warns) == 1
    # names known again: listeners hear None, the watchdog follows the market status again
    await s.handle_message(feed_market_info({"NSE_INDEX": pb.NORMAL_OPEN, "NSE_FO": pb.NORMAL_OPEN}))
    assert seen[-1] is None and s.status_problem is None and s.silence_watch_active()


async def test_unknown_status_value_is_reported() -> None:
    s = market_stream()
    seen: list[str | None] = []
    s.add_status_problem_listener(seen.append)
    await s.handle_message(feed_market_info({"NSE_INDEX": pb.NORMAL_OPEN, "NSE_FO": 99}))
    assert s.message_errors == 0
    assert seen == ["unknown status NSE_FO=UNKNOWN_99"]


async def test_known_names_with_the_market_closed_are_not_a_problem() -> None:
    s = market_stream()
    seen: list[str | None] = []
    s.add_status_problem_listener(seen.append)
    await s.handle_message(feed_market_info({"NSE_INDEX": pb.NORMAL_CLOSE, "NSE_FO": pb.NORMAL_CLOSE,
                                             "BSE_EQ": pb.NORMAL_CLOSE}))
    assert seen == [] and s.status_problem is None


async def test_a_failing_status_listener_is_contained() -> None:
    s = market_stream()

    def boom(_: str | None) -> None:
        raise RuntimeError("listener bug")

    s.add_status_problem_listener(boom)
    await s.handle_message(feed_market_info({"NSE_FO": pb.NORMAL_OPEN}))
    assert s.status_problem is not None and s.message_errors == 0


async def test_upstox_connections_wire_the_status_problem_hook(tmp_path: Path) -> None:
    cfg = paper_cfg(tmp_path)
    seen: list[str | None] = []
    conn = upstox_connections(cfg, RiskHooks(lambda _: None, lambda _: None, seen.append))
    try:
        market = conn.feed.market  # type: ignore[attr-defined]
        await market.handle_message(feed_market_info({"NSE_INDEX": pb.NORMAL_OPEN}))
        assert seen and seen[0] is not None and "NSE_FO" in seen[0]
    finally:
        assert conn.aclose is not None
        await conn.aclose()


async def test_the_paper_session_alerts_when_the_watchdog_is_off(tmp_path: Path) -> None:
    cfg = paper_cfg(tmp_path)
    wall = FakeWallClock(at(9, 14))
    conns = FakeConnections(wall)
    s = session(cfg, wall, conns)
    bot = await s.start()
    try:
        assert conns.hooks is not None and conns.hooks.on_feed_status_problem is not None
        conns.hooks.on_feed_status_problem("segment NSE_FO not in the feed's market status")
        conns.hooks.on_feed_status_problem(None)  # known again: no alert
        alerts = [a for a in bot.stack.alerts.alerts if a.title == "Feed silence watchdog OFF"]
        assert len(alerts) == 1
        a = alerts[0]
        assert a.severity is RiskSeverity.WARNING and a.kind is AlertKind.ERROR
        assert "NSE_FO" in a.message and "30s without fresh market data" in a.message
        assert TelegramAlertSink(token=TOKEN, chat_id=CHAT, settings=cfg.settings.alerts.telegram).wants(a)
        assert not bot.stack.kill_switch.active  # an alert, not a kill
    finally:
        await s.shutdown()
