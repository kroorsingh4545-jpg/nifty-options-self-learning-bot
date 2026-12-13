"""TradingBot — builds and runs the whole PAPER system.

Startup sequence (``prepare``):
 1. CRITICAL if no NSE holidays are configured for the current year (the
    risk gate then blocks every new entry)
 2. load the Upstox instrument list: NIFTY options (nearest expiry -> strike
    universe), the current-month NIFTY future, and ALL lot sizes
 3. restore the PAPER broker's book (orders, positions, cash) from the
    persisted orders and fills, then the daily loss guard, kill switch and
    open trades from SQLite
 4. build strategies (NIFTY_FUT strategies get the current-month future) and
    re-apply today's per-direction entry counts; resolver, gateway, engine;
    wire tick -> candle -> engine
 5. subscribe NIFTY index + current future (+ India VIX, recording only);
    new-day reset (clears only day-scoped blocks from PREVIOUS days;
    persistent kills stay)
 6. startup reconciliation (a mismatch triggers the kill switch)

Scheduled jobs (``schedule``), all IST:
 * candle flush (1 s)          * stale-entry expiry (5 s)
 * square-off check (5 s)      * strike-universe recenter (30 s; also the
   recording-only next-expiry universe)
 * periodic reconciliation (<= 300 s)
 * control plane (1 s): dashboard commands + published state snapshot
 * daily 09:00 start-of-day (Mon-Fri): refresh the instrument list (with
   retries; on failure a CRITICAL alert, and new entries stay blocked until a
   list for today is loaded), roll the futures contract after expiry, new-day
   reset, reconciliation
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import date, datetime, time
from typing import Any

from broker.broker_interface import Broker, MarketDataSource
from broker.paper_broker import BookEntry, PaperBroker
from broker.upstox_rate_limiter import backoff_delay
from config.settings import BotConfig
from core.clock import now_ist
from core.engine import TradingEngine
from core.enums import EvidenceSource, OptionType, OrderStatus, RiskSeverity, StrategyStatus, TradingMode
from core.event_bus import EventBus
from core.interfaces import ChainedFilter, PassThroughFilter, SignalFilter, StrategyProtocol
from core.mode_controller import ModeController
from core.models import Instrument, OrderRequest
from core.scheduler import TradingScheduler
from core.state_manager import StateManager
from data.candle_builder import CandleBuilder
from data.instruments import InstrumentMaster, build_master
from data.market_data import MarketDataService
from data.storage.repositories import Repositories
from execution.stack import ExecutionStack, build_stack
from ml.inference_service import InferenceService, StrategyModels
from ml.model_registry import LoadedModel
from monitoring.alerts import Alert, AlertSink
from monitoring.json_logger import get_logger
from runtime.contracts import OptionContractResolver, OptionUniverse
from runtime.control import ControlService
from runtime.gateway import RiskEntryGateway
from runtime.learning import LearningRecorder, build_learning
from runtime.ml import build_inference
from runtime.rl import RLRuntime, build_rl
from strategies.base_strategy import BaseStrategy
from strategies.registry import STRATEGY_CLASSES

log = get_logger(__name__)

Subscriber = Callable[[set[str], set[str]], Awaitable[None]]  # (add, remove)


def signal_source(cfg: BotConfig, sid: str) -> str:
    return str(cfg.strategies.strategies[sid].params.get("signal_instrument", "NIFTY_INDEX"))


def build_strategies(cfg: BotConfig, now_fn: Callable[[], datetime] = now_ist, *,
                     futures_key: str | None = None) -> list[BaseStrategy]:
    """``futures_key`` is the current-month NIFTY future resolved from the
    Upstox instrument list; strategies that need it are skipped without it."""
    out: list[BaseStrategy] = []
    inst = cfg.settings.instruments
    for sid, scfg in cfg.strategies.strategies.items():
        cls = STRATEGY_CLASSES.get(sid)
        if cls is None:
            log.critical("no implementation for configured strategy; skipped", extra={"strategy_id": sid})
            continue
        source = signal_source(cfg, sid)
        key = futures_key if source == "NIFTY_FUT" else inst.nifty_index_key
        if not key:
            log.critical("signal instrument unavailable; strategy disabled",
                         extra={"strategy_id": sid, "signal_instrument": source,
                                "detail": "no current-month NIFTY future in the Upstox instrument list"})
            continue
        out.append(cls(sid, scfg, signal_instrument_key=key, now_fn=now_fn))
    return out


class TradingBot:
    def __init__(
        self,
        cfg: BotConfig,
        *,
        repos: Repositories,
        broker: Broker,
        market_data: MarketDataService,
        source: MarketDataSource,
        subscriber: Subscriber | None = None,
        signal_filter: SignalFilter | None = None,
        now_fn: Callable[[], datetime] = now_ist,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        scheduler: TradingScheduler | None = None,
        reconcile_confirm_delay: float = 1.0,
        instrument_refresh_attempts: int = 5,
        instrument_retry_seconds: float = 30.0,
        wall_fn: Callable[[], datetime] = now_ist,
        ml_models: Mapping[str, StrategyModels] | None = None,
        ml_research: bool = False,
        rl_models: Mapping[str, LoadedModel] | None = None,
        rl_research: bool = False,
        evidence_source: EvidenceSource = EvidenceSource.UNKNOWN,
        alert_sinks: Sequence[AlertSink] = (),
        version_sources: Mapping[str, str] | None = None,
    ) -> None:
        if cfg.mode is not TradingMode.PAPER:
            raise RuntimeError("only PAPER mode can run in this build")
        self.cfg = cfg
        # strategy_id -> where its running version came from ("YAML" or a deployed version uid)
        self.version_sources = dict(version_sources or {})
        # Persisted timestamps follow the bot's clock (simulated in backtests).
        self.repos = repos.with_clock(now_fn)
        self.broker = broker
        self.md = market_data
        self.source = source
        self._subscriber = subscriber
        self._now = now_fn
        self._sleep = sleep
        self._refresh_attempts = max(1, instrument_refresh_attempts)
        self._retry_seconds = instrument_retry_seconds
        self.bus = EventBus(now_fn=now_fn)
        self.stack: ExecutionStack = build_stack(cfg, repos=self.repos, broker=broker, market_data=market_data,
                                                 alert_sinks=tuple(alert_sinks), now_fn=now_fn, sleep=sleep,
                                                 reconcile_confirm_delay=reconcile_confirm_delay)
        self.mode = ModeController(live_available=False, autonomy=cfg.settings.app.autonomy_level,
                                   token_type=cfg.env.upstox_token_type, now_fn=now_fn)
        self.filter: SignalFilter = signal_filter or PassThroughFilter()
        self._filter_injected = signal_filter is not None
        # Per-strategy ML models (HISTORICAL production models; research=True
        # allows SYNTHETIC research models in PAPER backtests only).
        self._ml_models = dict(ml_models or {})
        self._ml_research = ml_research
        self.inference: InferenceService | None = None
        # Per-strategy RL trade managers (Phase 8; same model policy as ML).
        self._rl_models = dict(rl_models or {})
        self._rl_research = rl_research
        self.rl: RLRuntime | None = None
        # Phase 9 LOG stage: what market data this session trades on (labels
        # every trade_journal row; only LIVE_FEED / HISTORICAL is evidence).
        self.evidence_source = EvidenceSource(evidence_source)
        self.learning: LearningRecorder | None = None
        self.scheduler = scheduler or TradingScheduler()
        session = cfg.settings.market_session
        self.candles = CandleBuilder(session_open=session.market_open, session_close=session.market_close,
                                     flush_grace_seconds=cfg.settings.websocket.candle_flush_grace_seconds,
                                     partial_tolerance_seconds=cfg.settings.websocket.candle_partial_tolerance_seconds)
        self.strategies: list[BaseStrategy] = []
        self.universe: OptionUniverse | None = None
        # Next weekly expiry, ATM +/- market_recording.next_expiry_band: subscribed for RECORDING only.
        # The resolver never sees it, so none of its contracts can be traded.
        self.recording_universe: OptionUniverse | None = None
        # Nearest expiry, ATM +/- market_recording.near_expiry_wing_band (off by default): RECORDING
        # only. The resolver uses self.universe, whose select() never leaves ATM +/- strike_band.
        self.wing_universe: OptionUniverse | None = None
        self._orphaned: set[str] = set()  # recording keys of a universe that no longer exists
        self.engine: TradingEngine | None = None
        self.instruments: dict[str, Instrument] = {}
        self.master: InstrumentMaster | None = None
        self.futures: Instrument | None = None
        self.instrument_summary: dict[str, object] = {}
        self.last_reset_day: date | None = None
        self._resolver: OptionContractResolver | None = None
        self._lag_blocked = False
        self._frozen_blocked = False
        self.control = ControlService(self, wall_fn=wall_fn)

    # ------------------------------------------------------------------ #
    @property
    def spot_key(self) -> str:
        return self.cfg.settings.instruments.nifty_index_key

    def spot(self) -> float | None:
        return self.md.ltp(self.spot_key)

    def market_hours(self, at: datetime) -> bool:
        return self.cfg.settings.market_session.is_open(at)

    async def load_instruments(self, today: date, instruments: Sequence[Instrument] | None = None) -> None:
        """Load the Upstox instrument list: the ONLY source of lot sizes, tick
        sizes, freeze quantities, expiries and the current-month future."""
        insts = list(instruments) if instruments is not None else await self.source.get_instruments(("NIFTY",))
        master = build_master(insts, today)
        self.instrument_summary = master.validate_nifty(today)
        expiry = master.nearest_option_expiry(today)
        previous = self.universe.subscribed if self.universe is not None else set()
        self.universe = OptionUniverse(master.nifty_options(expiry), expiry=expiry,
                                       band=self.cfg.settings.instruments.strike_band)
        self.universe.subscribed = set(previous)
        self._load_recording_universe(master, today)
        self.futures = master.current_month_future(today)
        self.master = master
        self.instruments = dict(master.by_key)
        if isinstance(self.broker, PaperBroker):
            self.broker.register_instruments(master.by_key.values())
        if self._resolver is not None:
            self._resolver.universe = self.universe
        log.info("instrument list ready", extra=self.instrument_summary)

    async def prepare(self, instruments: Sequence[Instrument] | None = None) -> None:
        s = self.stack
        today = self._now().date()
        session = self.cfg.settings.market_session
        if not session.holidays_known_for(today.year):
            log.critical("no NSE trading holidays configured for this year; ALL new entries are blocked",
                         extra={"year": today.year, "fix": "add NSE holidays to market_session.holidays"})
        await self.load_instruments(today, instruments)
        assert self.universe is not None and self.futures is not None
        if isinstance(self.broker, PaperBroker):
            self.broker.restore_book(self._paper_book_entries())
        s.guard.restore()
        s.kill_switch.restore()

        unrestorable = s.positions.restore(self.instruments)
        if unrestorable:
            log.critical("open trades could not be restored", extra={"trades": unrestorable})

        self.strategies = build_strategies(self.cfg, self._now, futures_key=self.futures.instrument_key)
        resolver = OptionContractResolver(universe=self.universe, strategies=dict(self.cfg.strategies.strategies),
                                          spot_fn=self.spot, quote_fn=self.md.get,
                                          block_fn=self.entry_block_reason)
        self._resolver = resolver
        gateway = RiskEntryGateway(self.cfg, s, self.broker)
        self._attach_ml()
        self._attach_learning()
        gateway.recorder = self.learning
        strategies: list[StrategyProtocol] = list(self.strategies)
        self.engine = TradingEngine(strategies=strategies, resolver=resolver, gateway=gateway,
                                    signal_filter=self.filter, bus=self.bus,
                                    state=StateManager([x.strategy_id for x in self.strategies]),
                                    market_hours=self.market_hours, now_fn=self._now)
        self.md.add_listener(self.candles.on_tick)
        self.md.add_listener(self.engine.on_tick)
        self.candles.add_listener(self.engine.on_candle)
        await self._subscribe(self.base_keys() | self.recording_keys(), set())
        self.new_day(today)
        self._restore_entry_counts(today)  # after new_day: it resets strategy day state
        await s.reconciler.reconcile("startup")
        log.info("bot prepared", extra={**self.instrument_summary,
                                        "strategies": [x.strategy_id for x in self.strategies]})

    def _attach_ml(self) -> None:
        """Use the ML inference service as the signal filter when any strategy
        enables ML (and no filter was injected). A strategy with ML enabled but
        no deployable model has every entry refused (fail-closed)."""
        enabled = [sid for sid, s in self.cfg.strategies.strategies.items() if s.ml.enabled]
        if not self._filter_injected and enabled:
            self._attach_signal_filter(enabled)
        self._attach_rl()

    def _attach_signal_filter(self, enabled: list[str]) -> None:
        missing = [sid for sid in enabled if self._ml_models.get(sid) is None
                   or self._ml_models[sid].signal_filter is None]
        if missing:
            log.critical("ML is enabled but no deployable signal-filter model was loaded: entries for these "
                         "strategies are refused (fail-closed)", extra={"strategies": missing})
        self.inference = build_inference(self, self._ml_models, research=self._ml_research)
        self.filter = self.inference
        log.info("ML signal filter attached", extra={"strategies": enabled, "research": self._ml_research,
                                                     "models": {k: v.versions() for k, v in self._ml_models.items()}})

    def _attach_learning(self) -> None:
        """Trade journal + ENTRY / EXIT feature snapshots (read-only towards
        trading). Shares the ML / RL feature engine when there is one."""
        if not self.cfg.settings.learning.journal_enabled:
            return
        features = (self.inference.features if self.inference is not None
                    else self.rl.advisor.features if self.rl is not None else None)
        self.learning = build_learning(self, data_source=self.evidence_source, features=features)

    def _attach_rl(self) -> None:
        """RL trade manager for strategies with ``rl.enabled``. Its entry
        decision is chained AFTER the signal filter (it can only veto); a
        strategy with RL enabled but no deployable model has every entry
        refused (fail-closed) and its open trades keep their configured
        stop / target / trailing."""
        enabled = [sid for sid, s in self.cfg.strategies.strategies.items() if s.rl.enabled]
        if not enabled:
            return
        missing = [sid for sid in enabled if sid not in self._rl_models]
        if missing:
            log.critical("RL is enabled but no deployable RL model was loaded: entries for these strategies are "
                         "refused (fail-closed)", extra={"strategies": missing})
        features = self.inference.features if self.inference is not None else None
        self.rl = build_rl(self, self._rl_models, research=self._rl_research, features=features)
        self.filter = ChainedFilter(self.filter, self.rl.advisor)
        log.info("RL trade manager attached", extra={"strategies": enabled, "research": self._rl_research,
                                                     "models": {k: v.record.model_version
                                                                for k, v in self._rl_models.items()}})

    def _paper_book_entries(self) -> list[BookEntry]:
        """Persisted PAPER orders + fills, oldest first, for the paper broker."""
        fills: dict[int, list[tuple[int, float, float]]] = defaultdict(list)
        for f in self.repos.fills.list_all():
            fills[f.order_id].append((f.quantity, f.price, f.charges))
        out: list[BookEntry] = []
        for o in self.repos.orders.list_all():
            if o.status in (OrderStatus.CREATED, OrderStatus.UNKNOWN) or o.id is None:
                continue
            req = OrderRequest(client_order_id=o.client_order_id, mode=o.mode, strategy_id=o.strategy_id,
                               instrument_key=o.instrument_key, side=o.side, quantity=o.quantity,
                               order_type=o.order_type, product=o.product, price=o.price or None,
                               trigger_price=o.trigger_price or None, paper_order_id=o.paper_order_id)
            out.append(BookEntry(req, o.status, o.trading_symbol, tuple(fills.get(o.id, ()))))
        return out

    def _restore_entry_counts(self, today: date) -> None:
        for strat in self.strategies:
            counts = self.repos.trades.count_created_by_option_type(strat.strategy_id, today)
            if counts:
                strat.restore_entries(today, {OptionType(k): n for k, n in counts.items()})
                log.info("strategy entry counts restored", extra={"strategy_id": strat.strategy_id, **counts})

    def _load_recording_universe(self, master: InstrumentMaster, today: date) -> None:
        rec = self.cfg.settings.market_recording
        previous = self.recording_universe.subscribed if self.recording_universe is not None else set()
        expiries = master.option_expiries(today)
        if rec.enabled and rec.next_expiry_band > 0 and len(expiries) > 1:
            self.recording_universe = OptionUniverse(master.nifty_options(expiries[1]), expiry=expiries[1],
                                                     band=rec.next_expiry_band)
            self.recording_universe.subscribed = set(previous)
        else:
            self.recording_universe = None
            self._orphaned |= previous
        previous = self.wing_universe.subscribed if self.wing_universe is not None else set()
        if rec.enabled and rec.near_expiry_wing_band > self.cfg.settings.instruments.strike_band and expiries:
            # Overlaps the trading universe inside ATM +/- strike_band (a shared key is kept while
            # either wants it); only the strikes beyond it are extra subscriptions.
            self.wing_universe = OptionUniverse(master.nifty_options(expiries[0]), expiry=expiries[0],
                                                band=rec.near_expiry_wing_band)
            self.wing_universe.subscribed = set(previous)
        else:
            self.wing_universe = None
            self._orphaned |= previous

    def base_keys(self) -> set[str]:
        """Always-subscribed instruments: NIFTY index (+ current future). The
        entry gates (frozen price, feed lag) read only these."""
        keys = {self.spot_key}
        if self.futures is not None:
            keys.add(self.futures.instrument_key)
        return keys

    def recording_keys(self) -> set[str]:
        """Instruments subscribed only so they can be recorded (India VIX).
        No trading decision and no entry gate ever reads them."""
        rec = self.cfg.settings.market_recording
        return {self.cfg.settings.instruments.india_vix_key} if rec.enabled and rec.record_vix else set()

    def market_keys(self) -> set[str]:
        """Non-option instruments whose quotes are recorded (market_quotes)."""
        return self.base_keys() | self.recording_keys()

    def subscribed_keys(self) -> set[str]:
        keys = self.base_keys() | self.recording_keys()
        for u in (self.universe, self.recording_universe, self.wing_universe):
            if u is not None:
                keys |= u.subscribed
        return keys

    async def _subscribe(self, add: set[str], remove: set[str]) -> None:
        if (add or remove) and self._subscriber is not None:
            await self._subscriber(add, remove)

    def instrument_block_reason(self) -> str | None:
        """Entries need today's instrument list (expiries, lot sizes, the
        current future); a stale or missing list blocks them."""
        today = self._now().date()
        if self.master is None or self.master.loaded_for != today:
            loaded = self.master.loaded_for.isoformat() if self.master else None
            return f"instrument list not loaded for {today} (last loaded {loaded}): new entries blocked"
        return None

    def feed_lag_block_reason(self) -> str | None:
        """New entries are blocked while the NIFTY feed lag (median local
        receipt - exchange time of recent index ticks) is above
        ``websocket.max_entry_feed_lag_seconds``: candles, signals and the
        session clock disagree. Only the entry path (contract resolution)
        consults this; stops, targets, trailing, square-off and manual exits
        never do."""
        limit = self.cfg.settings.websocket.max_entry_feed_lag_seconds
        lag = self.md.feed_lag(self.spot_key)
        blocked = lag is not None and abs(lag) > limit
        if blocked and not self._lag_blocked:
            log.warning("new entries blocked: NIFTY feed lag too high (exits unaffected)",
                        extra={"feed_lag_seconds": round(lag or 0.0, 3), "limit_seconds": limit})
        elif not blocked and self._lag_blocked:
            log.warning("new entries allowed again: NIFTY feed lag back within limit",
                        extra={"feed_lag_seconds": round(lag, 3) if lag is not None else None,
                               "limit_seconds": limit})
        self._lag_blocked = blocked
        if not blocked:
            return None
        return (f"NIFTY feed lag {lag:+.1f}s exceeds \u00b1{limit:g}s (PC clock off or feed delayed): "
                "new entries blocked, exits unaffected")

    def frozen_price_block_reason(self) -> str | None:
        """New entries are blocked during market hours while the NIFTY index or
        the current future keeps ticking at one unchanged price for longer than
        ``websocket.max_frozen_price_seconds``: signals and strike selection
        would use a price that is not moving. Exits never consult this.

        Only checked while new entries are still allowed today (market hours,
        before ``risk.time_rules.no_new_entries_after``): after the cut-off a
        quiet index near the close blocks nothing, so it raises no block (and
        no dashboard banner); an episode still open at the cut-off ends there."""
        limit = self.cfg.settings.websocket.max_frozen_price_seconds
        now = self._now()
        entries_open = self.market_hours(now) and now.time() < self.cfg.risk.time_rules.no_new_entries_after
        frozen: dict[str, float] = {}
        if entries_open:
            for key in sorted(self.base_keys()):
                seconds = self.md.frozen_seconds(key)
                if seconds is not None and seconds > limit:
                    frozen[key] = round(seconds, 1)
        blocked = bool(frozen)
        if blocked and not self._frozen_blocked:
            log.warning("new entries blocked: NIFTY price frozen (exits unaffected)",
                        extra={"frozen_seconds": frozen, "limit_seconds": limit})
        elif not blocked and self._frozen_blocked and not entries_open:
            log.info("frozen-price check ended: new entries are closed for today", extra={"limit_seconds": limit})
        elif not blocked and self._frozen_blocked:
            log.warning("new entries allowed again: NIFTY price moving", extra={"limit_seconds": limit})
        self._frozen_blocked = blocked
        if not blocked:
            return None
        return f"price unchanged for over {limit:g}s on {', '.join(frozen)}: new entries blocked, exits unaffected"

    def entry_block_reason(self) -> str | None:
        """Every reason new entries are blocked right now (None if none)."""
        reasons = [r for r in (self.instrument_block_reason(), self.feed_lag_block_reason(),
                               self.frozen_price_block_reason()) if r]
        return "; ".join(reasons) if reasons else None

    async def _refresh_instruments(self, day: date, instruments: Sequence[Instrument] | None) -> bool:
        last = ""
        for attempt in range(self._refresh_attempts):
            try:
                await self.load_instruments(day, instruments)
                return True
            except Exception as exc:
                last = f"{type(exc).__name__}: {exc}"
                log.error("instrument list refresh failed", extra={"attempt": attempt + 1, "error": last})
                if attempt + 1 < self._refresh_attempts:
                    await self._sleep(backoff_delay(attempt, self._retry_seconds, 4 * self._retry_seconds))
        msg = (f"instrument list for {day} could not be loaded after {self._refresh_attempts} attempts ({last}); "
               "new entries are blocked until it loads - restart the bot once the Upstox list is reachable")
        log.critical("instrument list refresh FAILED", extra={"day": day.isoformat(), "error": last})
        if self.stack.notify is not None:
            self.stack.notify.send(Alert(RiskSeverity.CRITICAL, "Instrument list refresh failed", msg))
        return False

    async def start_of_day(self, day: date, instruments: Sequence[Instrument] | None = None) -> None:
        """Daily pre-open job: refresh the instrument list (lot sizes may be
        revised; expiries move on), roll NIFTY_FUT strategies to the new
        current-month future after expiry, then the new-day reset and a
        reconciliation, so a position carried over from yesterday is checked
        against the broker before the open. If the list cannot be loaded the
        day still rolls, but entries stay blocked (``instrument_block_reason``)."""
        old_future = self.futures.instrument_key if self.futures else None
        if await self._refresh_instruments(day, instruments):
            await self._roll_future(old_future)
        self.new_day(day)
        await self.stack.reconciler.reconcile("start_of_day")

    async def _roll_future(self, old_future: str | None) -> None:
        assert self.futures is not None
        new_future = self.futures.instrument_key
        if old_future != new_future:
            log.warning("NIFTY futures contract rolled", extra={"from": old_future, "to": new_future,
                                                                "symbol": self.futures.trading_symbol})
            for strat in self.strategies:
                if signal_source(self.cfg, strat.strategy_id) == "NIFTY_FUT":
                    strat.set_signal_instrument(new_future)
            if self.inference is not None:
                self.inference.features.set_futures_key(new_future)
            if self.learning is not None:
                self.learning.features.set_futures_key(new_future)
            held = {t.instrument.instrument_key for t in self.stack.positions.open_trades()}
            remove = {old_future} - held if old_future else set()
            await self._subscribe({new_future}, remove)

    # ------------------------------------------------------------------ #
    def new_day(self, day: date) -> None:
        """New trading day. Clears only what belongs to PREVIOUS days:
        day-scoped (daily-loss) kill events, and PAUSED/KILLED strategy
        statuses last changed before today - unless a persistent kill still
        blocks that strategy (those need a named human reset). Today's
        breaches (e.g. after a mid-session restart) stay in force."""
        if self.last_reset_day == day:
            return
        s = self.stack
        s.guard.roll_day_if_needed()
        s.kill_switch.roll_day(day)
        now = self._now()
        for rec in self.repos.strategies.list_all():
            scfg = self.cfg.strategies.strategies.get(rec.strategy_id)
            if scfg is None:
                continue
            if not scfg.enabled:
                if rec.status is not StrategyStatus.DISABLED:
                    self.repos.strategies.set_status(rec.strategy_id, StrategyStatus.DISABLED, at=now)
            elif rec.status in (StrategyStatus.PAUSED, StrategyStatus.KILLED) and rec.updated_at.date() < day:
                if s.kill_switch.is_blocked(rec.strategy_id):
                    log.critical("strategy stays KILLED: persistent kill switch needs a named human reset",
                                 extra={"strategy_id": rec.strategy_id,
                                        "reason": s.kill_switch.block_reason(rec.strategy_id)})
                    continue
                self.repos.strategies.set_status(rec.strategy_id, StrategyStatus.ACTIVE, at=now)
                log.info("strategy re-activated for new day", extra={"strategy_id": rec.strategy_id})
        if self.engine is not None:
            self.engine.new_day(day)
        self.last_reset_day = day

    async def recenter_universe(self) -> None:
        if self.universe is None:
            return
        spot = self.spot()
        if spot is None:
            return
        held = {t.instrument.instrument_key for t in self.stack.positions.open_trades()}
        add, remove = self.universe.recenter(spot, keep=held)
        for rec_u in (self.recording_universe, self.wing_universe):
            if rec_u is not None:
                radd, rremove = rec_u.recenter(spot)
                add, remove = add | radd, remove | rremove
        remove |= self._orphaned
        self._orphaned = set()
        # A key leaves the feed only when nothing needs it any more: the two universes can share
        # keys on the day the next expiry becomes the nearest one, and held contracts, the index,
        # the future and VIX always stay.
        remove -= self.subscribed_keys() | held
        await self._subscribe(add, remove)

    def schedule(self) -> TradingScheduler:
        s = self.stack
        ex = self.cfg.settings.execution
        sch = self.scheduler
        sch.every("candle_flush", 1, lambda: self.candles.flush(self._now()))
        sch.every("expire_entries", 5, s.orders.expire_stale_entries)
        sch.every("square_off", ex.square_off_check_seconds, s.square_off.check)
        sch.every("reconcile", ex.reconcile_interval_seconds, lambda: s.reconciler.reconcile("periodic"))
        sch.every("recenter", 30, self.recenter_universe)
        sch.every("control", 1, self.control.tick)
        # kill switch: connected but silent market feed during market hours (no-op until the feed connects)
        sch.every("market_data_silence", 2, s.risk.check_market_data_silence)
        sch.daily("start_of_day", time(9, 0), lambda: self.start_of_day(self._now().date()))
        return sch

    # ------------------------------------------------------------------ #
    def start(self) -> None:
        if self.engine is None:
            raise RuntimeError("call prepare() first")
        self.engine.start()

    def pause(self) -> None:
        if self.engine is not None:
            self.engine.pause()

    def stop(self) -> None:
        if self.engine is not None:
            self.engine.stop()
        self.scheduler.shutdown()

    async def settle(self) -> None:
        for _ in range(3):
            if self.engine is not None:
                await self.engine.drain()
            await self.control.wait_idle()
            await self.stack.settle()

    def snapshot(self) -> dict[str, Any]:
        s = self.stack
        return {
            "mode": self.mode.mode.value,
            "autonomy": self.mode.autonomy.value,
            "engine": self.engine.state.snapshot() if self.engine else None,
            "strategies": [x.snapshot() for x in self.strategies],
            "daily": s.guard.snapshot(),
            "kill_switch": s.kill_switch.status(),
            "session_phase": s.square_off.phase().value,
            "open_trades": s.positions.open_trade_count(),
            "instruments": self.instrument_summary,
            "ml": dict(self.inference.last) if self.inference is not None else {},
            "rl": {"last": dict(self.rl.advisor.last), "applied": self.rl.applied[-20:],
                   "suspended": dict(self.rl.advisor.suspended)} if self.rl else {},
            "learning": self.learning.stats() if self.learning is not None else {},
        }
