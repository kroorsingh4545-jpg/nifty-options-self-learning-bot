"""WebSocket adapters: connect, subscribe, reconnect + resubscribe, heartbeat,
auth failure, retry exhaustion, subscription limits, connection limit."""

from __future__ import annotations

import asyncio
import heapq
import json
import random
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from broker import upstox_websocket
from broker.errors import ConnectionLimitError, TokenExpiredError
from broker.proto import MarketDataFeedV3_pb2 as pb
from broker.upstox_websocket import MarketDataStream, PortfolioStream, StreamState, SubscriptionLimitError
from config.loader import load_config
from config.settings import WebSocketSection
from core.enums import OrderStatus
from core.models import OrderUpdate, Tick
from tests.fakes import T0, FakeAuthorizer, FakeConnection, FakeConnector, feed_market_info, feed_option

FAST = WebSocketSection(
    reconnect_base_seconds=0.001,
    reconnect_max_seconds=0.005,
    max_reconnect_attempts=3,
    heartbeat_interval_seconds=0.02,
    heartbeat_timeout_seconds=0.02,
    stale_after_seconds=0.05,
    subscribe_chunk_size=2,
)


@pytest.fixture(autouse=True)
def _reset_active() -> Iterator[None]:
    upstox_websocket._ACTIVE_KINDS.clear()
    yield
    upstox_websocket._ACTIVE_KINDS.clear()


def sent_json(msgs: list[Any]) -> list[dict[str, Any]]:
    out = []
    for m in msgs:
        assert isinstance(m, bytes), "subscription requests must be binary frames"
        out.append(json.loads(m.decode()))
    return out


async def until(cond: Any, timeout: float = 5.0) -> None:
    async def _poll() -> None:
        while not cond():
            await asyncio.sleep(0.002)

    await asyncio.wait_for(_poll(), timeout)


def make_market(connector: FakeConnector, auth: FakeAuthorizer | None = None,
                settings: WebSocketSection = FAST) -> tuple[MarketDataStream, list[Tick], list[tuple[str, str]]]:
    ticks: list[Tick] = []
    states: list[tuple[str, str]] = []
    s = MarketDataStream(authorize=(auth or FakeAuthorizer()).authorize_market_feed, connector=connector,
                         settings=settings, on_ticks=ticks.extend)
    s.add_state_listener(lambda kind, old, new: states.append((old.value, new.value)))
    return s, ticks, states


# --------------------------------------------------------------------------- #


async def test_connect_subscribe_and_receive_ticks() -> None:
    conn_factory = FakeConnector()
    stream, ticks, _ = make_market(conn_factory)
    await stream.subscribe(["NSE_FO|1", "NSE_FO|2", "NSE_FO|3"], "full")  # before connect: just registered
    task = asyncio.create_task(stream.run())
    conn = await conn_factory.wait_for_connections(1)
    await until(lambda: stream.connected)
    msgs = sent_json(conn.sent)
    assert [m["method"] for m in msgs] == ["sub", "sub"]  # chunked by 2
    assert sorted(k for m in msgs for k in m["data"]["instrumentKeys"]) == ["NSE_FO|1", "NSE_FO|2", "NSE_FO|3"]
    assert all(m["data"]["mode"] == "full" and m["guid"] for m in msgs)

    conn.push(feed_option("NSE_FO|1", 120.0, T0))
    await until(lambda: len(ticks) == 1)
    assert ticks[0].ltp == 120.0 and ticks[0].bid == 119.5
    await stream.stop()
    await asyncio.wait_for(task, 5)
    assert stream.state is StreamState.STOPPED


async def test_live_subscribe_unsubscribe_and_change_mode() -> None:
    cf = FakeConnector()
    stream, _, _ = make_market(cf)
    task = asyncio.create_task(stream.run())
    conn = await cf.wait_for_connections(1)
    await until(lambda: stream.connected)
    await stream.subscribe(["A"], "ltpc")
    await stream.subscribe(["A"], "full")
    await stream.subscribe(["A"], "full")  # no-op
    await stream.unsubscribe(["A", "ZZ"])
    msgs = sent_json(conn.sent)
    assert [(m["method"], m["data"].get("mode")) for m in msgs] == [("sub", "ltpc"), ("change_mode", "full"),
                                                                     ("unsub", None)]
    assert stream.subscriptions == {}
    await stream.stop()
    await task


async def test_reconnect_reauthorizes_and_resubscribes_everything() -> None:
    cf = FakeConnector()
    auth = FakeAuthorizer()
    stream, ticks, states = make_market(cf, auth)
    reconnects: list[int] = []
    stream.add_reconnect_listener(lambda: reconnects.append(1))
    await stream.subscribe(["K1", "K2"], "full")
    await stream.subscribe(["IDX"], "ltpc")
    task = asyncio.create_task(stream.run())
    first = await cf.wait_for_connections(1)
    await until(lambda: stream.connected)
    first.drop()  # server drops the socket

    second = await cf.wait_for_connections(2)
    await until(lambda: stream.connected and stream.connect_count == 2)
    resent = sent_json(second.sent)
    resubscribed = {k: m["data"]["mode"] for m in resent for k in m["data"]["instrumentKeys"]}
    assert resubscribed == {"K1": "full", "K2": "full", "IDX": "ltpc"}
    assert auth.calls == 2 and cf.urls[0] != cf.urls[1]  # fresh single-use URL each time
    assert reconnects == [1]
    assert ("CONNECTED", "RECONNECTING") in states
    second.push(feed_option("K1", 99.0, T0))
    await until(lambda: len(ticks) == 1)
    await stream.stop()
    await task


async def test_connect_failures_back_off_then_succeed() -> None:
    cf = FakeConnector(fail_first=2)
    stream, _, _ = make_market(cf)
    task = asyncio.create_task(stream.run())
    await cf.wait_for_connections(1)
    await until(lambda: stream.connected)
    assert cf.attempts == 3
    assert stream.reconnect_attempts == 0  # reset after a successful connect
    await stream.stop()
    await task


async def test_gives_up_after_max_attempts_and_reports_failed() -> None:
    cf = FakeConnector(fail_first=100)
    stream, _, states = make_market(cf)
    await asyncio.wait_for(stream.run(), 5)
    assert stream.state is StreamState.FAILED
    assert cf.attempts == FAST.max_reconnect_attempts + 1
    assert states[-1] == ("RECONNECTING", "FAILED")


async def test_auth_failure_stops_without_retry_loop() -> None:
    cf = FakeConnector()
    auth = FakeAuthorizer(fail_with=TokenExpiredError("expired"))
    stream, _, _ = make_market(cf, auth)
    await asyncio.wait_for(stream.run(), 5)
    assert stream.state is StreamState.AUTH_FAILED
    assert auth.calls == 1
    assert cf.attempts == 0


async def test_heartbeat_timeout_triggers_reconnect() -> None:
    cf = FakeConnector(pong=False)  # server never answers pings
    stream, _, _ = make_market(cf)
    task = asyncio.create_task(stream.run())
    await cf.wait_for_connections(2, timeout=2)
    assert cf.connections[0].pings >= 1
    assert cf.connections[0].closed
    assert "HeartbeatTimeout" in (stream.last_error or "")
    await stream.stop()
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def test_heartbeat_pings_sent_while_healthy() -> None:
    cf = FakeConnector()
    stream, _, _ = make_market(cf)
    task = asyncio.create_task(stream.run())
    conn = await cf.wait_for_connections(1)
    await until(lambda: conn.pings >= 3)
    assert stream.connect_count == 1  # pongs arrive, no reconnect
    await stream.stop()
    await task


async def test_stale_detection_when_silent() -> None:
    cf = FakeConnector()
    stream, _, _ = make_market(cf)
    task = asyncio.create_task(stream.run())
    conn = await cf.wait_for_connections(1)
    await until(lambda: stream.connected)
    conn.push(feed_option("K", 1.0, T0))
    await until(lambda: stream.messages_received == 1)
    assert not stream.is_stale()
    await asyncio.sleep(0.08)
    assert stream.is_stale()
    await stream.stop()
    await task


async def test_bad_message_does_not_kill_connection() -> None:
    cf = FakeConnector()
    stream, ticks, _ = make_market(cf)
    task = asyncio.create_task(stream.run())
    conn = await cf.wait_for_connections(1)
    conn.push(b"\x00\xffnot-protobuf")
    conn.push(feed_option("K", 5.0, T0))
    await until(lambda: len(ticks) == 1)
    assert stream.connect_count == 1
    await stream.stop()
    await task


# --------------------------------------------------------------------------- #
# Limits
# --------------------------------------------------------------------------- #


async def test_subscription_limits_enforced() -> None:
    stream, _, _ = make_market(FakeConnector())
    await stream.subscribe([f"K{i}" for i in range(2000)], "full")
    with pytest.raises(SubscriptionLimitError):
        await stream.subscribe(["one-more"], "full")
    assert "one-more" not in stream.subscriptions
    # Mixing modes switches to the (lower) combined limits: full -> 1500.
    with pytest.raises(SubscriptionLimitError, match="1500"):
        await stream.subscribe(["IDX"], "ltpc")


async def test_only_one_stream_of_each_kind() -> None:
    cf = FakeConnector()
    a, _, _ = make_market(cf)
    b, _, _ = make_market(cf)
    task = asyncio.create_task(a.run())
    await cf.wait_for_connections(1)
    with pytest.raises(ConnectionLimitError):
        await b.run()
    # A portfolio stream is a different kind and is allowed alongside.
    p = PortfolioStream(authorize=lambda: FakeAuthorizer().authorize_portfolio_feed(["order"]), connector=cf,
                        settings=FAST)
    ptask = asyncio.create_task(p.run())
    await cf.wait_for_connections(2)
    for s in (a, p):
        await s.stop()
    await asyncio.gather(task, ptask)


# --------------------------------------------------------------------------- #
# Portfolio stream
# --------------------------------------------------------------------------- #


async def test_portfolio_order_updates_parsed() -> None:
    cf = FakeConnector()
    updates: list[OrderUpdate] = []
    positions: list[dict[str, Any]] = []
    p = PortfolioStream(authorize=lambda: FakeAuthorizer().authorize_portfolio_feed(["order"]), connector=cf,
                        settings=FAST,
                        on_order_update=updates.append, on_position_update=positions.append)
    task = asyncio.create_task(p.run())
    conn = await cf.wait_for_connections(1)
    conn.push(json.dumps({
        "update_type": "order", "instrument_key": "NSE_FO|1", "transaction_type": "BUY", "quantity": 75,
        "filled_quantity": 25, "average_price": 120.5, "status": "open", "order_id": "2611030001",
        "tag": "LIVE-orb_options-abc", "order_timestamp": "2026-11-03 09:31:02", "status_message": "",
    }))
    conn.push(json.dumps({"update_type": "position", "instrument_token": "NSE_FO|1", "quantity": 25}))
    conn.push(json.dumps({"update_type": "holding"}))
    await until(lambda: updates and positions)
    u = updates[0]
    assert u.status is OrderStatus.PARTIALLY_FILLED
    assert u.broker_order_id == "2611030001" and u.client_order_id == "LIVE-orb_options-abc"
    await p.stop()
    await task

async def test_subscriptions_first_ticks_and_decode_errors_are_logged_and_counted(
        caplog: pytest.LogCaptureFixture) -> None:
    cf = FakeConnector()
    stream, ticks, _ = make_market(cf)
    await stream.subscribe(["NSE_FO|1", "NSE_FO|2", "NSE_FO|3"], "full")
    with caplog.at_level("INFO", logger="broker.upstox_websocket"):
        task = asyncio.create_task(stream.run())
        conn = await cf.wait_for_connections(1)
        conn.push(b"\x00\xffnot-protobuf")
        conn.push(feed_option("NSE_FO|1", 5.0, T0))
        conn.push(feed_option("NSE_FO|2", 6.0, T0))
        await until(lambda: len(ticks) == 2)
        await stream.stop()
        await task
    events = [r.getMessage() for r in caplog.records]
    subs = [r for r in caplog.records if r.getMessage() == "market data subscription request sent"]
    assert len(subs) == 1  # one line per request, not per chunk
    assert subs[0].__dict__["instruments"] == 3 and subs[0].__dict__["frames"] == 2
    assert events.count("first market data ticks after connect") == 1
    assert stream.message_errors == 1 and stream.ticks_received == 2
    assert stream.last_message_age() is not None


# --------------------------------------------------------------------------- #
# Feed reconnect fixes (9 Dec 2026: 10 s lost closing every dead socket, silent
# connect failures, false heartbeat drops while data was still flowing)
# --------------------------------------------------------------------------- #


def fast(**over: Any) -> WebSocketSection:
    return WebSocketSection(**{**FAST.model_dump(), **over})


class VirtualClock:
    """Virtual time for the stream's own sleeps: time moves only when every task is waiting."""

    def __init__(self) -> None:
        self.t = 0.0
        self.sleeps: list[float] = []
        self._timers: list[tuple[float, int, asyncio.Future[None]]] = []
        self._n = 0

    def monotonic(self) -> float:
        return self.t

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        fut: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._n += 1
        heapq.heappush(self._timers, (self.t + seconds, self._n, fut))
        await fut

    async def run_until(self, cond: Callable[[], bool], limit: float) -> None:
        while True:
            for _ in range(50):
                await asyncio.sleep(0)
            if cond() or self.t > limit:
                return
            while self._timers and self._timers[0][2].done():  # its sleeper was cancelled
                heapq.heappop(self._timers)
            assert self._timers, "nothing scheduled: the stream is stuck"
            when, _, fut = heapq.heappop(self._timers)
            self.t = max(self.t, when)
            fut.set_result(None)


OPEN = {"NSE_INDEX": pb.NORMAL_OPEN, "NSE_FO": pb.NORMAL_OPEN}


async def test_new_feed_settings_are_loaded_from_settings_yaml() -> None:
    ws = load_config(use_default_env_file=False).settings.websocket
    assert ws.heartbeat_timeout_seconds == 20 and ws.heartbeat_interval_seconds == 15
    assert ws.silence_timeout_seconds == 12 and ws.close_timeout_seconds == 2
    assert ws.reconnect_fast_attempts == 4 and ws.reconnect_fast_max_seconds == 2
    assert ws.max_reconnect_attempts == 20 and ws.reconnect_max_seconds == 60  # unchanged


async def test_dead_feed_is_detected_within_about_12_seconds_while_the_market_is_open() -> None:
    clock = VirtualClock()
    cf = FakeConnector()  # pongs still arrive: only the silence watchdog can see this dead feed
    stream = MarketDataStream(authorize=FakeAuthorizer().authorize_market_feed, connector=cf,
                              settings=WebSocketSection(), clock=clock)  # the real defaults
    await stream.subscribe(["NSE_INDEX|Nifty 50", "NSE_FO|1"], "full")
    task = asyncio.create_task(stream.run())
    await clock.run_until(lambda: stream.connected, 5)
    conn = cf.connections[0]
    conn.push(feed_market_info(OPEN))
    conn.push(feed_option("NSE_FO|1", 120.0, T0))
    await clock.run_until(lambda: stream.messages_received == 2, 5)
    last_data = clock.t
    dropped: list[float] = []
    stream.add_state_listener(lambda _k, _o, new: dropped.append(clock.t) if new is StreamState.RECONNECTING else None)
    await clock.run_until(lambda: bool(dropped), 60)
    assert dropped, "a dead feed during the session must be dropped"
    assert 12.0 < dropped[0] - last_data <= 12.5
    assert "FeedSilenceTimeout" in (stream.last_error or "")
    await clock.run_until(lambda: stream.connect_count == 2, 80)
    assert stream.connect_count == 2  # and it reconnects
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def test_a_quiet_feed_outside_normal_trading_is_not_dropped() -> None:
    clock = VirtualClock()
    cf = FakeConnector()
    stream = MarketDataStream(authorize=FakeAuthorizer().authorize_market_feed, connector=cf,
                              settings=WebSocketSection(), clock=clock)
    task = asyncio.create_task(stream.run())
    await clock.run_until(lambda: stream.connected, 5)
    cf.connections[0].push(feed_market_info({"NSE_INDEX": pb.NORMAL_CLOSE, "NSE_FO": pb.NORMAL_OPEN}))
    await clock.run_until(lambda: stream.connect_count > 1, 120)
    assert clock.t > 120 and stream.connect_count == 1 and cf.connections[0].pings >= 7  # pongs keep it alive
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def test_silence_watchdog_needs_subscriptions_and_normal_trading_on_both_segments() -> None:
    stream, _, _ = make_market(FakeConnector())
    stream.market_status = {"NSE_INDEX": "NORMAL_OPEN", "NSE_FO": "NORMAL_OPEN"}
    assert not stream.silence_watch_active()  # nothing subscribed (start-up): no ticks are expected
    await stream.subscribe(["NSE_FO|1"], "full")
    assert stream.silence_watch_active()
    for other in ("PRE_OPEN_END", "NORMAL_CLOSE", "CLOSING_START"):
        stream.market_status = {"NSE_INDEX": other, "NSE_FO": "NORMAL_OPEN"}
        assert not stream.silence_watch_active()
    stream.market_status = {"NSE_INDEX": "NORMAL_OPEN"}  # NSE_FO unknown
    assert not stream.silence_watch_active()


async def test_the_portfolio_stream_has_no_silence_watchdog() -> None:
    p = PortfolioStream(authorize=lambda: FakeAuthorizer().authorize_portfolio_feed(["order"]),
                        connector=FakeConnector(), settings=FAST)
    p.market_status = {"NSE_INDEX": "NORMAL_OPEN", "NSE_FO": "NORMAL_OPEN"}  # type: ignore[attr-defined]
    assert not p.watches_silence and not p.silence_watch_active()


async def test_late_pong_while_data_flows_keeps_the_connection(caplog: pytest.LogCaptureFixture) -> None:
    cf = FakeConnector(pong=False)  # Upstox never answers the ping ...
    stream, _, _ = make_market(cf, settings=fast(heartbeat_timeout_seconds=0.1))
    task = asyncio.create_task(stream.run())
    conn = await cf.wait_for_connections(1)

    async def feed() -> None:  # ... but market data keeps flowing
        while True:
            conn.push(feed_option("NSE_FO|1", 120.0, T0))
            await asyncio.sleep(0.005)

    pusher = asyncio.create_task(feed())
    with caplog.at_level("WARNING", logger="broker.upstox_websocket"):
        await until(lambda: stream.late_pongs >= 2)
    assert stream.connect_count == 1 and len(cf.connections) == 1
    assert any(r.getMessage() == "websocket pong late but data still arriving; connection kept"
               for r in caplog.records)
    pusher.cancel()  # now the feed really dies: no pong and no data -> dropped as before
    await cf.wait_for_connections(2, timeout=3)
    assert "HeartbeatTimeout" in (stream.last_error or "") and "no message meanwhile" in (stream.last_error or "")
    await stream.stop()
    await asyncio.wait_for(task, 5)


class _Transport:
    def __init__(self, conn: FakeConnection) -> None:
        self.conn = conn
        self.aborted = 0

    def abort(self) -> None:
        self.aborted += 1
        self.conn.inbox.put_nowait(ConnectionError("aborted"))


class _NoCloseFrameConnection(FakeConnection):
    """Like Upstox: close() never completes (no close frame comes back)."""

    def __init__(self) -> None:
        super().__init__()
        self.transport = _Transport(self)

    async def close(self) -> None:
        self.closed = True
        await asyncio.Event().wait()


class _NoCloseFrameConnector(FakeConnector):
    async def __call__(self, url: str) -> FakeConnection:
        self.attempts += 1
        self.urls.append(url)
        conn = _NoCloseFrameConnection()
        self.connections.append(conn)
        self.new_connection.set()
        return conn


async def test_closing_a_dead_socket_never_waits_for_a_close_frame() -> None:
    cf = _NoCloseFrameConnector()
    stream, _, _ = make_market(cf, settings=fast(close_timeout_seconds=0.05))
    task = asyncio.create_task(stream.run())
    first = await cf.wait_for_connections(1)
    await until(lambda: stream.connected)
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    first.drop()
    second = await cf.wait_for_connections(2, timeout=2)
    assert loop.time() - t0 < 1.0  # was 10 s with the library's close timeout
    assert first.transport.aborted == 1  # type: ignore[attr-defined]
    await until(lambda: stream.connected)
    t1 = loop.time()
    await stream.stop()  # stop() is bounded too
    await asyncio.wait_for(task, 2)
    # stop() aborts, then the run loop's own cleanup closes again (a no-op on a real transport)
    assert loop.time() - t1 < 1.0 and second.transport.aborted >= 1  # type: ignore[attr-defined]


async def test_every_failed_connect_attempt_is_logged_with_its_error_type(caplog: pytest.LogCaptureFixture) -> None:
    secret_url = "wss://feed.example/market?code=SINGLE-USE-SECRET"
    calls = {"auth": 0, "connect": 0}

    async def authorize() -> str:
        calls["auth"] += 1
        if calls["auth"] == 1:
            raise RuntimeError("authorize hiccup")
        return secret_url

    inner = FakeConnector()

    async def connector(url: str) -> FakeConnection:
        calls["connect"] += 1
        if calls["connect"] <= 2:
            raise TimeoutError(f"timed out opening {url}")
        return await inner(url)

    stream = MarketDataStream(authorize=authorize, connector=connector, settings=FAST)
    with caplog.at_level("WARNING", logger="broker.upstox_websocket"):
        task = asyncio.create_task(stream.run())
        await inner.wait_for_connections(1)
        await until(lambda: stream.connected)
        await stream.stop()
        await asyncio.wait_for(task, 5)
    recs = [r for r in caplog.records if r.getMessage() == "websocket connect attempt failed"]
    got = [(r.__dict__["attempt"], r.__dict__["phase"], r.__dict__["error_type"]) for r in recs]
    assert got == [(1, "authorize", "RuntimeError"), (2, "connect", "TimeoutError"), (3, "connect", "TimeoutError")]
    assert all("elapsed_s" in r.__dict__ for r in recs)
    assert all("SECRET" not in r.__dict__["error"] and "wss://" not in r.__dict__["error"] for r in recs)
    assert "<url>" in recs[1].__dict__["error"]


async def test_first_reconnect_waits_are_short_then_backoff_grows_as_before() -> None:
    clock = VirtualClock()
    cf = FakeConnector(fail_first=6)
    stream = MarketDataStream(authorize=FakeAuthorizer().authorize_market_feed, connector=cf,
                              settings=WebSocketSection(), clock=clock, rng=random.Random(7))  # noqa: S311 - jitter
    task = asyncio.create_task(stream.run())
    await clock.run_until(lambda: stream.connected, 200)
    waits = clock.sleeps[:6]
    assert 0.5 <= waits[0] <= 1.0
    assert all(1.0 <= w <= 2.0 for w in waits[1:4])  # capped at reconnect_fast_max_seconds (was 2-4, 4-8)
    assert 8.0 <= waits[4] <= 16.0 and 16.0 <= waits[5] <= 32.0  # unchanged from here on
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
