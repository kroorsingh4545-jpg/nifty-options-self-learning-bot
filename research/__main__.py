"""Research command line: ``python -m research <command>``.

Commands::

    init               create / migrate the research database
    status             row counts, fetch log summary, observations
    smoke              live check of the research data sources (about 7 read-only calls)
    history            download daily + 1-minute NIFTY index and India VIX history
    contracts          save the current NIFTY option contract list (strike/expiry per key)
    chain-snapshot     save option-chain snapshots of the nearest expiries (+ next monthly)
    chain-schedule     take chain snapshots at the research.yaml chain.schedule times today, then exit
    pcr-oi             Upstox 1-minute PCR + end-of-day OI per strike, last 14 days not yet saved (max 12 calls)
    pcr-oi-import DIR  one-off: import saved Upstox PCR / OI replies (pcr_1m_<date>.json, oi_<date>.json); no call

Every command that calls Upstox is refused on weekdays inside
``history.blocked_window`` (08:30-15:40 IST), so research never competes
with a running PAPER session for the rate limit. ``contracts`` and
``chain-snapshot`` (a few calls each) may opt in with ``--during-session``;
so may ``chain-schedule`` (about 5 calls per scheduled time);
``history``, ``pcr-oi`` and ``smoke`` never can.
    summarize-quotes   copy the bot's recorded option quotes into 1-minute bars (trading.db read-only)
    archive-quotes     copy the bot's raw 5-second option and market quotes (trading.db read-only)
    data-quality       data-quality audit of recorded sessions (trading.db read-only); JSON also stored
    shadow             counterfactual outcome + volatility evidence of every recorded signal (D2, D3); JSON stored
    variants           forward shadow variants A and B (sv.v1) next to the current ORB, per session; JSON stored
    intraday-vol       India VIX vs realised NIFTY variance over 15-60 minute windows, three clocks (D3); JSON stored
    regime-validate    regime + Momentum Pulse hypotheses, purged walk-forward by year on 2022+ history (D4)
    decision-report    the shadow engine's pre-registered forward evaluation (D7); JSON also stored
    orb-direction      how often historical ORB signals moved their own way after 30 and 60 minutes (D7)
    vwap-study         Study S1: VWAP+EMA on history (INDEX PROXY, ESTIMATED options), calibration; JSON stored
    orb-study          ORB study E1: Groww ORB replication, our exit vs theirs, ESTIMATED option structures; JSON stored
    calendar           derived session calendar + weekly expiries for a year
    forecast           build forecast (before each session) and outcome rows from stored history
    report [--json]    forecast-vs-reality and volatility report (markdown, or JSON); JSON also stored

This is the research composition root: the only research module that builds
the Upstox client. It loads the bot configuration read-only (the Upstox
token is read by ``config.loader`` and never printed), refuses anything but
PAPER mode, gives research its own smaller rate limiter, and hands research
code a ``ReadOnlySource`` (no order, account or portfolio methods).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sqlite3
import sys
import time as clock
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

from backtest.cost_model import CostModel
from broker.charges import ChargeCalculator
from broker.upstox_rate_limiter import UpstoxRateLimiter
from broker.upstox_rest import UpstoxRestClient
from config.loader import ConfigError, load_config
from config.settings import BotConfig, EffectiveRateLimits, WindowLimits
from core.clock import IST, now_ist
from core.enums import OrderSide, TradingMode
from research.audit.daily_close import close_flags, use_minute_closes
from research.audit.data_quality import QualityThresholds, consecutive_clean, day_quality, render_text
from research.collect.archive import archive_recorded_quotes
from research.collect.chain import SnapshotResult, capture_contracts, run_chain_schedule, snapshot_chains
from research.collect.history import BulkDownloadBlockedError, download_daily, download_minutes, ensure_outside_window
from research.collect.pcr_oi import PcrOiRefusedError, PcrOiSummary, download_pcr_oi, import_saved
from research.collect.quotes import summarize_recorded_quotes
from research.config import BlockedWindow, ForecastSection, ResearchConfig, load_research_config
from research.decision.bias import VarianceBias
from research.decision.evaluate import evaluate as evaluate_engine
from research.decision.evaluate import render_text as render_engine
from research.decision.orb_direction import orb_direction
from research.decision.orb_direction import render_text as render_orb_direction
from research.decision.rules import RULES_V1, RULES_VERSION
from research.decision.shadow import decision_rows
from research.forecast.analysis import full_report
from research.forecast.intraday import minute_closes_by_day, trailing_overnight_shares
from research.forecast.intraday import render_text as render_intraday
from research.forecast.intraday import study as intraday_study
from research.forecast.intraday import windows as intraday_windows
from research.forecast.run import run_build
from research.orb_study.data import data_check, exclusion_reason, make_session
from research.orb_study.options import Fills, Market
from research.orb_study.registration import STUDY_E1
from research.orb_study.study import Limits
from research.orb_study.study import render_text as render_orb_study
from research.orb_study.study import run as run_orb_study
from research.regime.orb import OrbRule
from research.regime.pulse import Cutoffs
from research.regime.pulse import fit as fit_pulse
from research.regime.regime import RegimeSettings
from research.regime.samples import DailyHistory, Sample, SampleSettings, build_samples
from research.regime.shadow import RegimeContext, regime_rows
from research.regime.validate import evaluate as validate_hypotheses
from research.regime.validate import render_text as render_validation
from research.reports.forecast_report import render_markdown
from research.sessions import SessionCalendar, weekly_expiries
from research.shadow.calibrate import ActualTrade
from research.shadow.evidence import VolContext, evidence_rows, gap_weights, weekend_gap_weight
from research.shadow.report import evidence_summary, render_decisions, render_evidence, render_regime, summarize
from research.shadow.report import render_text as render_shadow
from research.shadow.rules import TradeRules
from research.shadow.run import ShadowInputs, evaluate
from research.shadow.signals import from_log_records, from_table_rows, merge, parse_log_lines
from research.shadow.simulate import Contract, Quote
from research.shadow.variant_rules import VARIANTS_VERSION
from research.shadow.variants import VariantInputs, variant_a, variant_b
from research.shadow.variants import render_text as render_variants
from research.shadow.variants import report as variants_report
from research.smoke import run_smoke
from research.sources import ReadOnlyAnalyticsSource, ReadOnlySource
from research.store import ResearchStore
from research.trading_readonly import (
    TradingDbUnavailableError,
    closed_trades,
    index_close_at,
    index_minute_bars,
    index_minute_closes,
    open_trading_db_readonly,
    raw_quotes,
    recorded_days,
    recorded_signals,
    signal_rows,
)
from research.vwap_study.calibrate import Key, candle_end_of_entry, compare
from research.vwap_study.registration import STUDY_S1
from research.vwap_study.signals import Candle5, VwapEmaRule, five_minute_candles, vwap_ema_signals
from research.vwap_study.study import Gate
from research.vwap_study.study import render_text as render_vwap_study
from research.vwap_study.study import run as run_vwap_study

NETWORK_COMMANDS = frozenset({"smoke", "history", "pcr-oi", "contracts", "chain-snapshot", "chain-schedule"})
SESSION_ALLOWED_COMMANDS = frozenset({"contracts", "chain-snapshot", "chain-schedule"})


def network_guard(command: str, *, during_session: bool, now: datetime, window: BlockedWindow) -> str | None:
    """Why ``command`` may not call Upstox now, or ``None`` when it may."""
    if command not in NETWORK_COMMANDS:
        return None
    if during_session and command in SESSION_ALLOWED_COMMANDS:
        return None
    try:
        ensure_outside_window(now, window)
    except BulkDownloadBlockedError as exc:
        hint = " (or pass --during-session)" if command in SESSION_ALLOWED_COMMANDS else ""
        return f"{exc}{hint}"
    return None


def research_limits(cfg: BotConfig, share: float) -> EffectiveRateLimits:
    """``share`` of the bot's effective (already 20 %-buffered) limits."""
    eff = cfg.risk.rate_limits.effective

    def scale(w: WindowLimits) -> WindowLimits:
        return WindowLimits(per_second=max(1, int(w.per_second * share)),
                            per_minute=max(1, int(w.per_minute * share)),
                            per_30_minutes=max(1, int(w.per_30_minutes * share)))

    return EffectiveRateLimits(order_api=scale(eff.order_api), standard_api=scale(eff.standard_api))


async def _with_rest(cfg: BotConfig, rcfg: ResearchConfig,
                     work: Callable[[UpstoxRestClient], Awaitable[int]]) -> int:
    if not cfg.env.upstox_credentials_present:
        print("UPSTOX_ACCESS_TOKEN is not configured (set it in .env); nothing was called.")
        return 2
    limiter = UpstoxRateLimiter(research_limits(cfg, rcfg.rate_share), cfg.settings.broker.circuit_breaker,
                                queue_timeout=rcfg.queue_timeout_seconds)
    rest = UpstoxRestClient.from_config(cfg, limiter)
    try:
        return await work(rest)
    finally:
        await rest.aclose()


async def _with_source(cfg: BotConfig, rcfg: ResearchConfig,
                       work: Callable[[ReadOnlySource], Awaitable[int]]) -> int:
    return await _with_rest(cfg, rcfg, lambda rest: work(ReadOnlySource(rest)))


def _to_date(value: str) -> date:
    return now_ist().date() if value.strip().lower() == "today" else date.fromisoformat(value)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m research", description="Isolated research layer (read-only).")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("init")
    sub.add_parser("status")
    sub.add_parser("smoke")
    h = sub.add_parser("history")
    h.add_argument("--what", choices=("all", "daily", "minutes"), default="all")
    h.add_argument("--keys", default="nifty,vix", help="comma list of: nifty, vix")
    h.add_argument("--to", type=_to_date, default=None,
                   help="last date: YYYY-MM-DD or 'today' (default: yesterday)")
    sub.add_parser("pcr-oi")
    imp = sub.add_parser("pcr-oi-import")
    imp.add_argument("dir", help="folder with pcr_1m_<date>.json / oi_<date>.json (or its raw/ subfolder)")
    for name in sorted(SESSION_ALLOWED_COMMANDS):
        sub.add_parser(name).add_argument("--during-session", action="store_true",
                                          help="allow during the weekday session window (a few calls)")
    q = sub.add_parser("summarize-quotes")
    q.add_argument("--day", type=date.fromisoformat, action="append", default=None)
    a = sub.add_parser("archive-quotes")
    a.add_argument("--day", type=date.fromisoformat, action="append", default=None)
    dq = sub.add_parser("data-quality")
    dq.add_argument("--day", type=date.fromisoformat, action="append", default=None,
                    help="day(s) to audit (default: every recorded day)")
    dq.add_argument("--json", action="store_true", help="print JSON instead of text")
    dq.add_argument("--expected-contracts", type=int, default=None,
                    help="option contracts the bot keeps subscribed (default: from the bot configuration)")
    va = sub.add_parser("variants")
    va.add_argument("--day", type=date.fromisoformat, action="append", default=None,
                    help="session(s) to (re)compute (default: every session with archived option quotes)")
    va.add_argument("--json", action="store_true", help="print JSON instead of text")
    sh = sub.add_parser("shadow")
    sh.add_argument("--day", type=date.fromisoformat, action="append", default=None,
                    help="only signals of these day(s) (default: every recorded signal)")
    sh.add_argument("--json", action="store_true", help="print JSON instead of text")
    sh.add_argument("--no-log", action="store_true", help="do not rebuild pre-v7 signals from the bot's JSON log")
    sub.add_parser("intraday-vol").add_argument("--json", action="store_true", help="print JSON instead of text")
    sub.add_parser("regime-validate").add_argument("--json", action="store_true", help="print JSON instead of text")
    sub.add_parser("decision-report").add_argument("--json", action="store_true", help="print JSON instead of text")
    sub.add_parser("orb-direction").add_argument("--json", action="store_true", help="print JSON instead of text")
    vw = sub.add_parser("vwap-study")
    vw.add_argument("--json", action="store_true", help="print JSON instead of text")
    vw.add_argument("--start", type=date.fromisoformat, default=None, help="first session (trial run, not stored)")
    vw.add_argument("--end", type=date.fromisoformat, default=None, help="last session (trial run, not stored)")
    vw.add_argument("--calibrate-only", action="store_true", help="only the PAPER calibration and proxy check")
    orb = sub.add_parser("orb-study")
    orb.add_argument("--json", action="store_true", help="print JSON instead of text")
    orb.add_argument("--posthoc-ignore-stray-bars", action="store_true",
                     help="POST-HOC sensitivity: drop 1-minute bars outside 09:15-15:29 before the session rule")
    sub.add_parser("forecast")
    sub.add_parser("report").add_argument("--json", action="store_true", help="print JSON instead of markdown")
    c = sub.add_parser("calendar")
    c.add_argument("--year", type=int, default=None)
    return p


def _status(store: ResearchStore) -> int:
    for table in ("daily_candles", "minute_candles", "contracts", "chain_snapshots", "chain_snapshot_rows",
                  "quote_minute_bars", "quote_archive", "archive_log", "fetch_log", "observations",
                  "pcr_days", "pcr_minutes", "oi_days", "oi_strikes"):
        print(f"{table:22s} {store.count(table):>10,}")
    for r in store.con.execute("SELECT instrument_key, unit, interval, COUNT(*) n, SUM(rows) rows,"
                               " SUM(status='ERROR') errors, MAX(fetched_at) last FROM fetch_log"
                               " GROUP BY 1,2,3 ORDER BY 1,2,3"):
        print(f"  fetched {r['instrument_key']} {r['unit']}/{r['interval']}: {r['n']} requests, {r['rows']} rows, "
              f"{r['errors']} errors, last {r['last']}")
    for r in store.con.execute("SELECT name, value, evidence FROM observations ORDER BY name"):
        print(f"  observation {r['name']} = {r['value']} ({r['evidence']})")
    return 0


def _history(args: argparse.Namespace, cfg: BotConfig, rcfg: ResearchConfig, store: ResearchStore) -> int:
    names = {"nifty": rcfg.instruments.nifty_index_key, "vix": rcfg.instruments.india_vix_key}
    keys = [k.strip() for k in args.keys.split(",") if k.strip()]
    if not keys or set(keys) - set(names):
        print(f"--keys must be a comma list of: {', '.join(names)}")
        return 2
    end = args.to or now_ist().date() - timedelta(days=1)

    async def work(source: ReadOnlySource) -> int:
        for k in keys:
            if args.what in ("all", "daily"):
                s = await download_daily(source, store, names[k], start=rcfg.history.daily_from, end=end,
                                         chunk_years=rcfg.history.daily_chunk_years, now=now_ist,
                                         final_after=rcfg.forecast.daily_final_after)
                print(s.line())
            if args.what in ("all", "minutes"):
                s = await download_minutes(source, store, names[k], start=rcfg.history.minute_from, end=end,
                                           interval=rcfg.history.minute_interval, now=now_ist)
                print(s.line())
        if "nifty" in keys:  # the daily close vs the day's last 1-minute close (research store only, no call)
            flags = close_flags(store, names["nifty"], rcfg.forecast)
            for f in flags.values():
                print(f"DAILY CLOSE FLAGGED {f.line()}")
            if not flags:
                print("daily close check: every NIFTY daily close agrees with its 1-minute history")
        return 0

    return asyncio.run(_with_source(cfg, rcfg, work))


def _print_pcr_oi(summary: PcrOiSummary) -> int:
    for line in summary.lines():
        print(line)
    return 0 if summary.ok else 1


def _pcr_oi(cfg: BotConfig, rcfg: ResearchConfig, store: ResearchStore) -> int:
    session = cfg.settings.market_session

    async def work(rest: UpstoxRestClient) -> int:
        try:
            summary = await download_pcr_oi(
                ReadOnlyAnalyticsSource(rest), store, rcfg.instruments.nifty_index_key, rcfg.pcr_oi, now=now_ist(),
                is_trading_day=session.is_trading_day, holidays_known=session.holidays_known_for,
                sleep=asyncio.sleep, monotonic=clock.monotonic)
        except PcrOiRefusedError as exc:
            print(f"REFUSED: {exc}")
            return 2
        return _print_pcr_oi(summary)

    return asyncio.run(_with_rest(cfg, rcfg, work))


def _pcr_oi_import(args: argparse.Namespace, cfg: BotConfig, rcfg: ResearchConfig, store: ResearchStore) -> int:
    folder = Path(args.dir)
    if not folder.is_dir():
        print(f"not a folder: {folder}")
        return 2
    return _print_pcr_oi(import_saved(store, folder, rcfg.instruments.nifty_index_key, rcfg.pcr_oi,
                                      is_trading_day=cfg.settings.market_session.is_trading_day))


def _calendar(args: argparse.Namespace, cfg: BotConfig, rcfg: ResearchConfig, store: ResearchStore) -> int:
    sessions = store.daily_sessions(rcfg.instruments.nifty_index_key)
    if not sessions:
        print("no NIFTY daily candles in the research database yet: run `python -m research history --what daily`")
        return 1
    cal = SessionCalendar.from_sessions(sessions, configured_holidays=cfg.settings.market_session.holidays)
    year = args.year or now_ist().year
    print(f"observed sessions {cal.first} .. {cal.last}: {len(cal.trading_days)} regular, "
          f"{len(cal.special_sessions)} special, {len(cal.holidays)} weekday holidays")
    print(f"{year} holidays (from candles): {', '.join(map(str, cal.holidays_in(year))) or 'none observed'}")
    special = sorted(d for d in cal.special_sessions if d.year == year)
    print(f"{year} special sessions: {', '.join(map(str, special)) or 'none'}")
    if not cal.has_configured_year(year):
        print(f"  the bot config lists no {year} holidays: nothing to compare (the candle-derived list above is used)")
    for kind, days in cal.configured_mismatches(year).items():
        if days:
            print(f"  MISMATCH {kind}: {', '.join(map(str, days))}")
    observed = store.observed_expiries(rcfg.instruments.nifty_index_key)
    for e in weekly_expiries(date(year, 1, 1), date(year, 12, 31), rcfg.weekly_expiry_rules, cal, observed=observed):
        moved = f" (moved from {e.rule_date})" if e.shifted else ""
        print(f"  expiry {e.expiry} [{e.status}]{moved}")
    return 0


def shadow_rules(cfg: BotConfig, tick_size: float) -> dict[str, TradeRules]:
    """Each strategy's trade rules as plain values (the bot configuration is read
    here, in the composition root, and nowhere else in research). The strike step
    is the bot's universe step (``OptionUniverse`` default, 50), which is what the
    resolver selects on."""
    s = cfg.settings
    out = {}
    for sid, st in cfg.strategies.strategies.items():
        ss = st.strike_selection
        out[sid] = TradeRules(
            stop_mode=st.stop_loss.mode, stop_value=st.stop_loss.value, target_mode=st.take_profit.mode,
            target_value=st.take_profit.value, trailing_enabled=st.trailing.enabled, trailing_mode=st.trailing.mode,
            trailing_activation=st.trailing.activation, trailing_step=st.trailing.step, strike_mode=ss.mode,
            strike_offset=ss.offset_steps, min_premium=ss.min_premium, max_premium=ss.max_premium,
            min_volume=ss.liquidity.min_volume, min_oi=ss.liquidity.min_oi,
            max_spread_pct=ss.liquidity.max_spread_pct, tick_size=tick_size,
            slippage_ticks=s.paper_broker.slippage_ticks, entry_buffer_ticks=s.execution.entry_limit_buffer_ticks,
            entry_timeout_seconds=s.execution.entry_timeout_seconds,
            max_quote_age_seconds=s.paper_broker.max_quote_age_seconds,
            square_off_start=cfg.risk.time_rules.square_off_start)
    return out


def vwap_rule(cfg: BotConfig, *, volume_filter: bool = True) -> VwapEmaRule:
    """The vwap_ema signal rule as plain values (bot configuration read here only)."""
    st = cfg.strategies.strategies["vwap_ema"]
    p = st.params
    return VwapEmaRule(ema_period=int(p["ema_period"]), momentum_bars=int(p["momentum_bars"]),
                       min_volume_ratio=float(p["min_volume_ratio"]), max_vwap_crosses=int(p["max_vwap_crosses"]),
                       chop_lookback_bars=int(p["chop_lookback_bars"]),
                       max_entries=int(p["max_entries_per_direction_per_day"]), window_start=st.entry_window.start,
                       window_end=st.entry_window.end, timeframe=int(st.timeframe_minutes),
                       volume_filter=volume_filter)


def _ms(at: datetime) -> int:
    return int(at.timestamp() * 1000)


def _from_ms(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, tz=IST)


def _log_records(cfg: BotConfig) -> list[dict[str, object]]:
    """The bot's JSON log lines (current file and any rotated ones), read-only, in time order."""
    name = cfg.settings.logging.file_name
    files = sorted(cfg.log_directory.glob(f"{name}*")) if cfg.log_directory.is_dir() else []
    recs = [r for f in files for r in parse_log_lines(f.read_text(encoding="utf-8", errors="replace").splitlines())]
    return sorted(recs, key=lambda r: str(r.get("ts", "")))


def _option_contracts(store: ResearchStore, index_key: str) -> list[Contract]:
    """The stored NIFTY option contracts (strike / expiry / lot per instrument key)."""
    return [Contract(k, str(c["instrument_type"]), float(c["strike"]), date.fromisoformat(str(c["expiry"])),
                     int(c["lot_size"]))
            for k, c in store.contracts().items()
            if c["instrument_type"] in ("CE", "PE") and c["strike"] is not None and c["expiry"]
            and c["underlying_key"] == index_key]


def _quote_reader(store: ResearchStore) -> Callable[[str, datetime, datetime], list[Quote]]:
    """Archived 5-second option quotes of one contract between two receipt times."""
    def quotes(key: str, start: datetime, end: datetime) -> list[Quote]:
        return [Quote(_from_ms(r["received_ms"]), _from_ms(r["exchange_ms"]), r["ltp"], r["bid"], r["ask"],
                      r["bid_qty"], r["ask_qty"], r["volume_today"], r["oi"])
                for r in store.archived_quotes(key, _ms(start), _ms(end))]
    return quotes


def _variants(args: argparse.Namespace, cfg: BotConfig, rcfg: ResearchConfig, store: ResearchStore,
              trading: sqlite3.Connection) -> int:
    """Forward shadow variants A and B (pre-registered sv.v1) next to the current ORB's D2 shadow."""
    sc, nkey = rcfg.shadow, rcfg.instruments.nifty_index_key
    d2 = [r for r in store.shadow_rows(sc.sim_version) if r.get("strategy_id") == "orb_options"]
    days = sorted(store.archived_days("OPT"))
    if args.day:
        wanted = set(args.day)
        days = [d for d in days if d in wanted]
        d2 = [r for r in d2 if datetime.fromisoformat(str(r["generated_at"])).date() in wanted]

    def bars(day: date) -> dict[time, tuple[float, float, float, float]]:
        return index_minute_bars(trading, nkey, day) or store.minute_bars(nkey, day)

    inp = VariantInputs(rules=shadow_rules(cfg, sc.option_tick_size)["orb_options"],
                        contracts=_option_contracts(store, nkey), quotes=_quote_reader(store), bars=bars,
                        cost_fn=ChargeCalculator(cfg.settings.costs).round_trip, tz=IST)
    rows = variant_a(d2, inp) + variant_b(days, inp)
    store.upsert_variants(rows, at=now_ist())
    rep = variants_report(store.shadow_rows(sc.sim_version), store.variant_rows(VARIANTS_VERSION))
    body = json.dumps(rep, indent=1, default=str)
    store.save_report("shadow_variants", body)
    if not rep["sessions"]:
        print("no recorded sessions yet: run `python -m research archive-quotes` and `shadow` first")
    print(body if args.json else "\n".join(render_variants(rep)))
    return 0


def _shadow(args: argparse.Namespace, cfg: BotConfig, rcfg: ResearchConfig, store: ResearchStore,
            trading: sqlite3.Connection) -> int:
    sc = rcfg.shadow
    index_key = rcfg.instruments.nifty_index_key
    table = from_table_rows(signal_rows(trading))
    records = [] if args.no_log else _log_records(cfg)
    log, logged = from_log_records(records)
    signals = merge(table, log, logged)
    known = {x.signal_id for x in signals}
    unrebuilt = sorted({str(r["signal_id"]) for r in records
                        if r.get("event") == "signal processed" and r.get("signal_id")} - known)
    if args.day:
        days = set(args.day)
        signals = [x for x in signals if x.generated_at.date() in days]
    if not signals:
        print("no recorded signals (signals table or bot log) for the chosen day(s)")
        return 1
    contracts = _option_contracts(store, index_key)
    quotes = _quote_reader(store)

    def spot(at: datetime) -> tuple[float, str] | None:
        q = store.last_archived_quote(index_key, _ms(at), max_age_ms=int(sc.spot_max_age_seconds * 1000))
        if q is not None:
            return float(q["ltp"]), "INDEX_QUOTE"
        c = index_close_at(trading, index_key, at, timedelta(seconds=sc.spot_max_age_seconds * 2))
        return None if c is None else (c[0], "INDEX_1M_CLOSE")

    inp = ShadowInputs(rules=shadow_rules(cfg, sc.option_tick_size), contracts=contracts, quotes=quotes, spot=spot,
                       cost_fn=ChargeCalculator(cfg.settings.costs).round_trip,
                       trades=[ActualTrade.from_row(r) for r in closed_trades(trading)], sim_version=sc.sim_version,
                       entry_tolerance_ticks=sc.entry_tolerance_ticks, exit_tolerance_ticks=sc.exit_tolerance_ticks)
    rows, calib = evaluate(signals, inp)
    store.upsert_shadow(rows, at=now_ist())
    summary = summarize(rows, calib)
    evidence = evidence_rows(rows, _vol_context(cfg, rcfg, store, trading, inp.cost_fn))
    store.upsert_evidence(evidence, at=now_ist())
    ev_summary = evidence_summary(evidence, rows)
    history = _history_samples(cfg, rcfg, store)
    regimes = regime_rows(rows, _regime_context(cfg, rcfg, store, trading, history))
    store.upsert_regime(regimes, at=now_ist())
    decisions = _decisions(rcfg, rows, evidence, regimes, history)
    store.upsert_decisions(decisions, at=now_ist())
    body = json.dumps({"sim_version": sc.sim_version, "evidence_version": rcfg.volatility.evidence_version,
                       "summary": summary, "calibration": calib, "evidence_summary": ev_summary, "outcomes": rows,
                       "evidence": evidence, "regime": regimes, "decisions": decisions,
                       "unrebuilt_log_signals": unrebuilt}, indent=1, default=str)
    store.save_report("shadow", body)
    print(body if args.json else "\n".join(render_shadow(summary, rows, calib)
                                              + render_evidence(ev_summary, evidence, rows)
                                              + render_regime(regimes, rows)
                                              + render_decisions(decisions, rows)))
    if unrebuilt and not args.json:
        print(f"{len(unrebuilt)} logged signal(s) could not be rebuilt (no per-candle decision line or no "
              f"direction in the log, e.g. a session before per-candle decision logging): {', '.join(unrebuilt)}")
    return 0


def _nifty_daily(store: ResearchStore, key: str, fc: ForecastSection | None = None) -> pd.DataFrame:
    """NIFTY daily open / close; a flagged daily close (research.audit.daily_close) is replaced by the day's last
    1-minute close. ``fc`` is research.yaml's forecast section; without it the same defaults are used, so a
    caller that does not pass it still never sees a flagged close."""
    d = pd.read_sql("SELECT session_date, open AS o, close AS c FROM daily_candles WHERE instrument_key = ?"
                    " AND complete = 1 ORDER BY session_date", store.con, params=(key,))
    d["session_date"] = pd.to_datetime(d["session_date"]).dt.date
    return use_minute_closes(d, close_flags(store, key, fc or ForecastSection()))


def _vol_context(cfg: BotConfig, rcfg: ResearchConfig, store: ResearchStore, trading: sqlite3.Connection,
                 cost_fn: Callable[[int, float, float], float]) -> VolContext:
    v, index_key = rcfg.volatility, rcfg.instruments.nifty_index_key
    shares = trailing_overnight_shares(_nifty_daily(store, index_key, rcfg.forecast),
                                       lookback=v.overnight_lookback_sessions,
                                       reliable_from=rcfg.forecast.reliable_open_from,
                                       default=v.default_overnight_share)

    def share(day: date) -> float:
        return shares.get(day, v.default_overnight_share)

    def weights(day: date, expiry: date) -> list[float]:
        return gap_weights(day, expiry, cfg.settings.market_session.is_trading_day,
                           weekend_gap_weight(v.weekend_variance_multiple, share(day)))

    def option_quote(key: str, at: datetime) -> dict[str, object] | None:
        r = store.last_archived_quote(key, _ms(at), kind="OPT", max_age_ms=int(v.quote_max_age_seconds * 1000))
        return None if r is None else dict(r)

    def closes(start: datetime, end: datetime) -> list[float]:
        bars = index_minute_closes(trading, index_key, start, end) or store.minute_closes(index_key, start, end)
        return [c for _, c in bars]

    return VolContext(r=v.risk_free_rate, q=v.dividend_yield, horizon_minutes=v.horizon_minutes,
                      square_off=cfg.risk.time_rules.square_off_start, tick_size=rcfg.shadow.option_tick_size,
                      slippage_ticks=cfg.settings.paper_broker.slippage_ticks, evidence_version=v.evidence_version,
                      overnight_share=share, gap_weights=weights, option_quote=option_quote, index_closes=closes,
                      cost_fn=cost_fn)


def _intraday_vol(args: argparse.Namespace, rcfg: ResearchConfig, store: ResearchStore) -> int:
    v = rcfg.volatility

    def minutes(key: str) -> pd.DataFrame:
        return pd.read_sql("SELECT start_time, close FROM minute_candles WHERE instrument_key = ? AND"
                           " interval_minutes = 1 AND complete = 1 ORDER BY start_time", store.con, params=(key,))

    nifty, vix = minutes(rcfg.instruments.nifty_index_key), minutes(rcfg.instruments.india_vix_key)
    if nifty.empty or vix.empty:
        print("no NIFTY / India VIX 1-minute history yet: run `python -m research history` first")
        return 1
    shares = trailing_overnight_shares(_nifty_daily(store, rcfg.instruments.nifty_index_key, rcfg.forecast),
                                       lookback=v.overnight_lookback_sessions,
                                       reliable_from=rcfg.forecast.reliable_open_from,
                                       default=v.default_overnight_share)
    df = intraday_windows(minute_closes_by_day(nifty), minute_closes_by_day(vix), shares,
                          checkpoints=v.intraday_checkpoints, horizons=v.intraday_horizons,
                          default_share=v.default_overnight_share)
    rep = intraday_study(df, block=rcfg.forecast.block_bootstrap)
    body = json.dumps(rep, indent=1, default=str)
    store.save_report("intraday_vol", body)
    print(body if args.json else "\n".join(render_intraday(rep)))
    return 0 if rep.get("windows") else 1


def sample_settings(cfg: BotConfig, rcfg: ResearchConfig) -> SampleSettings:
    """Sample windows from research.yaml; the ORB rule from the bot's orb_options configuration."""
    g = rcfg.regime
    orb = cfg.strategies.strategies["orb_options"]
    p = orb.params
    rule = OrbRule(range_start=_hhmm(p.get("opening_range_start", "09:15")),
                   range_end=_hhmm(p.get("opening_range_end", "09:30")), window_start=orb.entry_window.start,
                   window_end=orb.entry_window.end, buffer_points=float(p.get("breakout_buffer_points", 5.0)),
                   min_range_points=float(p.get("min_range_points", 10.0)),
                   max_range_pct=float(p.get("max_range_pct", 1.5)),
                   max_entries=int(p.get("max_entries_per_direction_per_day", 1)),
                   timeframe=orb.timeframe_minutes, session_open=cfg.settings.market_session.market_open)
    return SampleSettings(checkpoints=g.checkpoints, horizon=g.horizon_minutes, lookback=g.lookback_bars,
                          adx_period=g.adx_period, atr_short=g.atr_short, atr_long=g.atr_long, orb=rule,
                          regime=RegimeSettings(lookback=g.vix_lookback_sessions, trend_sessions=g.trend_sessions))


def _hhmm(v: object) -> time:
    if isinstance(v, time):
        return v
    h, m = str(v).split(":")
    return time(int(h), int(m))


def _history_samples(cfg: BotConfig, rcfg: ResearchConfig, store: ResearchStore,
                     settings: SampleSettings | None = None) -> list[Sample]:
    """Every checkpoint and ORB sample of the stored 1-minute NIFTY history (point in time)."""
    nkey, vkey = rcfg.instruments.nifty_index_key, rcfg.instruments.india_vix_key
    m = pd.read_sql("SELECT start_time, open, high, low, close FROM minute_candles WHERE instrument_key = ? AND"
                    " interval_minutes = 1 AND complete = 1 ORDER BY start_time", store.con, params=(nkey,))
    bars: dict[date, dict[time, tuple[float, float, float, float]]] = {}
    for st, o, h, lo, c in m.itertuples(index=False):
        t = datetime.fromisoformat(str(st))
        bars.setdefault(t.date(), {})[t.time()] = (float(o), float(h), float(lo), float(c))
    vix_m = pd.read_sql("SELECT start_time, close FROM minute_candles WHERE instrument_key = ? AND"
                        " interval_minutes = 1 AND complete = 1 ORDER BY start_time", store.con, params=(vkey,))
    nd = _nifty_daily(store, nkey, rcfg.forecast)
    vd = pd.read_sql("SELECT session_date, close FROM daily_candles WHERE instrument_key = ? AND complete = 1"
                     " ORDER BY session_date", store.con, params=(vkey,))
    daily = DailyHistory([date.fromisoformat(str(d)) for d in nd["session_date"]], nd["o"].tolist(),
                         nd["c"].tolist(), [date.fromisoformat(str(d)) for d in vd["session_date"]],
                         vd["close"].tolist())
    v = rcfg.volatility
    shares = trailing_overnight_shares(nd, lookback=v.overnight_lookback_sessions,
                                       reliable_from=rcfg.forecast.reliable_open_from,
                                       default=v.default_overnight_share)
    sessions = store.daily_sessions(nkey)
    cal = SessionCalendar.from_sessions(sessions, configured_holidays=cfg.settings.market_session.holidays)
    expiries = {e.expiry for e in weekly_expiries(sessions[0], sessions[-1], rcfg.weekly_expiry_rules, cal,
                                                  observed=store.observed_expiries(nkey))} if sessions else set()
    return build_samples(bars, minute_closes_by_day(vix_m), daily, shares, expiries,
                         settings or sample_settings(cfg, rcfg), tz=IST, default_share=v.default_overnight_share)


def _decisions(rcfg: ResearchConfig, rows: list[dict[str, Any]], evidence: list[dict[str, Any]],
               regimes: list[dict[str, Any]], history: list[Sample]) -> list[dict[str, Any]]:
    """Engine verdicts (D7). The evidence must describe the hold the rules were registered for."""
    h = int(RULES_V1["horizon_minutes"])
    if rcfg.volatility.horizon_minutes != h or rcfg.regime.horizon_minutes != h:
        print(f"decision engine skipped: research.yaml horizons must equal the registered {h} minutes")
        return []
    var = RULES_V1["variance"]
    bias = VarianceBias(history, horizon=h, lookback=int(var["bias_lookback_sessions"]),
                        min_windows=int(var["bias_min_windows"]))
    return decision_rows(rows, evidence, regimes, bias)


def _decision_report(args: argparse.Namespace, rcfg: ResearchConfig, store: ResearchStore) -> int:
    decisions = store.decision_rows(rcfg.shadow.sim_version, RULES_VERSION)
    if not decisions:
        print("no engine verdicts yet: run `python -m research shadow` first")
        return 1
    rep = evaluate_engine(decisions, store.shadow_rows(rcfg.shadow.sim_version))
    body = json.dumps(rep, indent=1, default=str)
    store.save_report("decision_engine", body)
    print(body if args.json else "\n".join(render_engine(rep)))
    return 0


def _orb_direction(args: argparse.Namespace, cfg: BotConfig, rcfg: ResearchConfig, store: ResearchStore) -> int:
    base = sample_settings(cfg, rcfg)
    by_h = {h: [s for s in _history_samples(cfg, rcfg, store, replace(base, horizon=h)) if s.kind == "ORB"]
            for h in (30, 60)}
    if not any(by_h.values()):
        print("no NIFTY 1-minute history yet: run `python -m research history` first")
        return 1
    rep = orb_direction(by_h)
    days = sorted({s.day for v in by_h.values() for s in v})
    rep_all = {"from": str(days[0]), "to": str(days[-1]), "horizons": rep}
    store.save_report("orb_direction", json.dumps(rep_all, indent=1, default=str))
    print(json.dumps(rep_all, indent=1, default=str) if args.json
          else "\n".join(render_orb_direction(rep, first=str(days[0]), last=str(days[-1]))))
    return 0


def orb_study_fills(cfg: BotConfig, tick: float, lot: int) -> Fills:
    """ORB study E1 execution costs: the backtest cost model with the configured charge rates and slippage."""
    cm = CostModel(cfg.settings.costs, slippage_ticks=cfg.settings.paper_broker.slippage_ticks)

    def charges(side: str, qty: int, price: float) -> float:
        return cm.calculator.compute(OrderSide[side], qty, price).total

    return Fills(quote=lambda mid: cm.quote(max(mid, tick), tick), charges=charges,
                 slippage=cm.slippage_ticks * tick, tick=tick, lot=lot)


def _orb_study(args: argparse.Namespace, cfg: BotConfig, rcfg: ResearchConfig, store: ResearchStore) -> int:
    nkey, vkey = rcfg.instruments.nifty_index_key, rcfg.instruments.india_vix_key
    q = ("SELECT start_time, open, high, low, close FROM minute_candles WHERE instrument_key = ? AND"
         " interval_minutes = 1 AND complete = 1 ORDER BY start_time")
    day_bars: dict[date, dict[time, tuple[float, float, float, float]]] = {}
    for st, o, h, lo, c in store.con.execute(q, (nkey,)):
        t = datetime.fromisoformat(str(st))
        day_bars.setdefault(t.date(), {})[t.time()] = (float(o), float(h), float(lo), float(c))
    vix_bars: dict[date, dict[time, float]] = {}
    for st, _o, _h, _lo, c in store.con.execute(q, (vkey,)):
        t = datetime.fromisoformat(str(st))
        vix_bars.setdefault(t.date(), {})[t.time()] = float(c)
    if not day_bars:
        print("no NIFTY 1-minute history yet: run `python -m research history` first")
        return 1
    posthoc = bool(getattr(args, "posthoc_ignore_stray_bars", False))
    if posthoc:  # found after the registered run: single flat pre-open / post-close ticks excluded whole sessions
        day_bars = {day: {k: b for k, b in bars.items() if time(9, 15) <= k <= time(15, 29)}
                    for day, bars in day_bars.items()}
    d = STUDY_E1["data"]
    min_bars, lot = int(d["session"]["min_bars"]), int(d["lot_size"])
    sessions = store.daily_sessions(nkey)
    cal = SessionCalendar.from_sessions(sessions, configured_holidays=cfg.settings.market_session.holidays)
    first, last = min(day_bars), max(day_bars)
    hol = [h for y in range(first.year, last.year + 1) for h in cal.holidays_in(y) if first <= h <= last]
    check = data_check(day_bars, vix_bars, min_bars=min_bars, weekday_holidays=hol)
    vd = pd.read_sql("SELECT session_date, close FROM daily_candles WHERE instrument_key = ? AND complete = 1"
                     " ORDER BY session_date", store.con, params=(vkey,))
    vix_close = {date.fromisoformat(str(x)): float(c) for x, c in zip(vd["session_date"], vd["close"], strict=True)}
    vix_days = sorted(vix_close)
    used = [day for day in sorted(day_bars) if exclusion_reason(day_bars[day], min_bars=min_bars) is None]
    prepared = []
    for day in used:
        prev = [x for x in vix_days if x < day][-1:] if vix_days else []
        prepared.append(make_session(day, day_bars[day], vix_bars.get(day), vix_close[prev[0]] if prev else None))
    v = rcfg.volatility
    shares = trailing_overnight_shares(_nifty_daily(store, nkey, rcfg.forecast),
                                       lookback=v.overnight_lookback_sessions,
                                       reliable_from=rcfg.forecast.reliable_open_from,
                                       default=v.default_overnight_share)
    expiries = sorted(e.expiry for e in weekly_expiries(sessions[0], last + timedelta(days=14),
                                                        rcfg.weekly_expiry_rules, cal,
                                                        observed=store.observed_expiries(nkey)))

    def expiry_of(day: date) -> date | None:
        return next((e for e in expiries if e >= day), None)

    def share(day: date) -> float:
        return shares.get(day, v.default_overnight_share)

    def weights(day: date, expiry: date) -> list[float]:
        return gap_weights(day, expiry, cal.is_trading_day, weekend_gap_weight(v.weekend_variance_multiple,
                                                                                share(day)))

    tick = rcfg.shadow.option_tick_size
    orb = cfg.strategies.strategies["orb_options"]
    mk = Market(expiry_of=expiry_of, gap_weights=weights, overnight_share=share, r=v.risk_free_rate,
                q=v.dividend_yield, strike_step=orb.strike_selection.strike_step)
    limits = Limits(capital=float(orb.allocated_capital), risk_per_trade=float(orb.sizing.risk_per_trade),
                    max_daily_loss=float(orb.risk.max_daily_loss))
    rep = run_orb_study(prepared, mk=mk, fills=orb_study_fills(cfg, tick, lot), our_rules=shadow_rules(cfg, tick)[
        "orb_options"], orb_rule=sample_settings(cfg, rcfg).orb, tz=IST, limits=limits, data=check,
        progress=lambda m: print(m, file=sys.stderr, flush=True))
    if posthoc:
        rep["posthoc"] = ("POST-HOC sensitivity (not registered): 1-minute bars outside 09:15-15:29 were dropped "
                          "before the registered session rule, so sessions whose only fault was a stray flat "
                          "pre-open or post-close bar are included")
    rep["limits"] = {"capital": limits.capital, "risk_per_trade": limits.risk_per_trade,
                     "max_daily_loss": limits.max_daily_loss}
    rep["expiry_switch"] = [str(e) for e in expiries if date(2025, 8, 20) <= e <= date(2025, 9, 10)]
    body = json.dumps(rep, indent=1, default=str)
    store.save_report("orb_e1_study_posthoc_stray_bars" if posthoc else "orb_e1_study", body)
    print(body if args.json else "\n".join(render_orb_study(rep)))
    return 0


def _index_minutes(store: ResearchStore, key: str, start: date | None,
                   end: date | None) -> dict[date, dict[time, tuple[float, float, float, float]]]:
    """1-minute bars of one research-store instrument by session, optionally restricted to [start, end]."""
    q = ("SELECT start_time, open, high, low, close FROM minute_candles WHERE instrument_key = ? AND"
         " interval_minutes = 1 AND complete = 1 AND start_time >= ? AND start_time < ? ORDER BY start_time")
    lo = (start or date(2000, 1, 1)).isoformat()
    hi = ((end or date(2100, 1, 1)) + timedelta(days=1)).isoformat()
    out: dict[date, dict[time, tuple[float, float, float, float]]] = {}
    for st, o, h, low, c in store.con.execute(q, (key, lo, hi)):
        t = datetime.fromisoformat(str(st))
        out.setdefault(t.date(), {})[t.time()] = (float(o), float(h), float(low), float(c))
    return out


def _proxy_candles(day_bars: dict[date, dict[time, tuple[float, float, float, float]]],
                   days: list[date]) -> list[Candle5]:
    """INDEX PROXY candles: 5-minute index candles, every candle volume 1 (time-weighted VWAP)."""
    return [c for day in days for c in five_minute_candles(day, {t: (*b, 1.0) for t, b in day_bars[day].items()})]


def _vwap_calibration(cfg: BotConfig, rcfg: ResearchConfig, store: ResearchStore) -> dict[str, object]:
    """S1 calibration: PAPER vwap_ema signals / trades vs the rule replayed on the recorded futures candles and on
    the index proxy; proxy check on every session with futures candles. Read-only on the trading database."""
    trading = open_trading_db_readonly(cfg.database_path)
    try:
        sig_rows = trading.execute("SELECT candle_end, option_type, underlying_key FROM signals"
                                   " WHERE strategy_id = 'vwap_ema' ORDER BY candle_end").fetchall()
        trade_rows = trading.execute("SELECT entry_time, option_type, net_pnl FROM trades"
                                     " WHERE strategy_id = 'vwap_ema' AND mode = 'PAPER' ORDER BY entry_time"
                                     ).fetchall()
        fut_keys = sorted({str(r["underlying_key"]) for r in sig_rows
                           if str(r["underlying_key"]).startswith("NSE_FO")})
        fut: dict[str, list[Candle5]] = {}
        for k in fut_keys:
            rows = trading.execute("SELECT start_time, open, high, low, close, volume FROM candles WHERE"
                                   " instrument_key = ? AND timeframe_minutes = 5 AND complete = 1"
                                   " ORDER BY start_time", (k,)).fetchall()
            fut[k] = []
            for r in rows:
                t = datetime.fromisoformat(str(r["start_time"]))
                fut[k].append(Candle5(t.date(), t.time(), float(r["open"]), float(r["high"]), float(r["low"]),
                                      float(r["close"]), float(r["volume"] or 0)))
    finally:
        trading.close()

    def key(day: date, t: time, opt: str) -> Key:
        return (day, t, 1 if opt == "CE" else -1)

    paper_sigs = [key(datetime.fromisoformat(str(r["candle_end"])).date(),
                      datetime.fromisoformat(str(r["candle_end"])).time(), str(r["option_type"])) for r in sig_rows]
    paper_trades = []
    for r in trade_rows:
        t = datetime.fromisoformat(str(r["entry_time"]))
        paper_trades.append(key(t.date(), candle_end_of_entry(t), str(r["option_type"])))
    real, no_filter = vwap_rule(cfg), vwap_rule(cfg, volume_filter=False)
    replay: list[Key] = []
    replay_no_filter: list[Key] = []
    fut_days: set[date] = set()
    for cs in fut.values():  # each contract alone: the bot restarts its indicators on a contract change
        fut_days |= {c.day for c in cs}
        replay += [(s.day, s.candle_end, s.direction) for s in vwap_ema_signals(cs, real)]
        replay_no_filter += [(s.day, s.candle_end, s.direction) for s in vwap_ema_signals(cs, no_filter)]
    first = min([k[0] for k in paper_trades + paper_sigs], default=None)
    idx = _index_minutes(store, rcfg.instruments.nifty_index_key, first - timedelta(days=10) if first else None,
                         None) if first else {}
    proxy = [(s.day, s.candle_end, s.direction) for s in vwap_ema_signals(_proxy_candles(idx, sorted(idx)),
                                                                          no_filter)]
    sig_from = min([k[0] for k in paper_sigs], default=None)
    both = fut_days & set(idx)  # the proxy check compares sessions with futures AND index candles
    return {
        "futures_contracts": {k: [str(cs[0].day), str(cs[-1].day), len({c.day for c in cs})]
                              for k, cs in fut.items() if cs},
        "index_last_session": str(max(idx)) if idx else None,
        "paper_signals_vs_futures_replay": compare(
            "paper", [k for k in paper_sigs if k[0] in fut_days], "replay",
            [k for k in replay if sig_from is not None and k[0] >= sig_from]),
        "paper_trades_vs_futures_replay": compare("paper", [k for k in paper_trades if k[0] in fut_days],
                                                  "replay", replay),
        "paper_trades_vs_proxy": compare("paper", [k for k in paper_trades if k[0] in idx], "proxy",
                                         [k for k in proxy if first is not None and k[0] >= first]),
        "proxy_check_days": [str(x) for x in sorted(both)],
        "proxy_check_real_vs_proxy": compare("real", [k for k in replay if k[0] in both], "proxy",
                                             [k for k in proxy if k[0] in both]),
        "proxy_check_real_without_volume_filter_vs_proxy": compare(
            "real", [k for k in replay_no_filter if k[0] in both], "proxy", [k for k in proxy if k[0] in both]),
        "paper_trades_without_futures_candles": [f"{k[0]} {k[1]:%H:%M}" for k in paper_trades
                                                 if k[0] not in fut_days],
        "paper_trades": len(trade_rows),
        "paper_trades_net_total": round(sum(float(r["net_pnl"] or 0) for r in trade_rows), 2),
        "notes": ["the futures replay starts each contract with a cold EMA (the bot seeds it from the previous "
                  "session), so the first session of each contract can differ",
                  "index proxy candles exist only up to the research store's last session"],
    }


def _vwap_study(args: argparse.Namespace, cfg: BotConfig, rcfg: ResearchConfig, store: ResearchStore) -> int:
    """Study S1 (design STUDY_S1). --start / --end restrict a TRIAL run, which is not stored."""
    calib = _vwap_calibration(cfg, rcfg, store)
    if args.calibrate_only:
        print(json.dumps(calib, indent=1, default=str))
        return 0
    nkey, vkey = rcfg.instruments.nifty_index_key, rcfg.instruments.india_vix_key
    warm = args.start - timedelta(days=10) if args.start else None  # EMA warm-up sessions before the start
    day_bars = _index_minutes(store, nkey, warm, args.end)
    vix_bars = {dd: {t: b[3] for t, b in bars.items()}
                for dd, bars in _index_minutes(store, vkey, warm, args.end).items()}
    if not day_bars:
        print("no NIFTY 1-minute history yet: run `python -m research history` first")
        return 1
    d = STUDY_S1["data"]
    min_bars, lot = int(d["session"]["min_bars"]), int(d["lot_size"])
    sessions = store.daily_sessions(nkey)
    cal = SessionCalendar.from_sessions(sessions, configured_holidays=cfg.settings.market_session.holidays)
    used = [day for day in sorted(day_bars) if exclusion_reason(day_bars[day], min_bars=min_bars) is None]
    in_range = [day for day in used if args.start is None or day >= args.start]
    first, last = min(day_bars), max(day_bars)
    hol = [h for y in range(first.year, last.year + 1) for h in cal.holidays_in(y) if first <= h <= last]
    check = data_check({k: b for k, b in day_bars.items() if args.start is None or k >= args.start}, vix_bars,
                       min_bars=min_bars, weekday_holidays=hol)
    keep = set(in_range)
    signals = [g for g in vwap_ema_signals(_proxy_candles(day_bars, used), vwap_rule(cfg, volume_filter=False))
               if g.day in keep]
    vd = pd.read_sql("SELECT session_date, close FROM daily_candles WHERE instrument_key = ? AND complete = 1"
                     " ORDER BY session_date", store.con, params=(vkey,))
    vix_close = {date.fromisoformat(str(x)): float(c) for x, c in zip(vd["session_date"], vd["close"], strict=True)}
    vix_days = sorted(vix_close)
    prepared = []
    for day in in_range:
        prev = [x for x in vix_days if x < day][-1:] if vix_days else []
        prepared.append(make_session(day, day_bars[day], vix_bars.get(day), vix_close[prev[0]] if prev else None))
    v = rcfg.volatility
    shares = trailing_overnight_shares(_nifty_daily(store, nkey), lookback=v.overnight_lookback_sessions,
                                       reliable_from=rcfg.forecast.reliable_open_from,
                                       default=v.default_overnight_share)
    expiries = sorted(e.expiry for e in weekly_expiries(sessions[0], last + timedelta(days=14),
                                                        rcfg.weekly_expiry_rules, cal,
                                                        observed=store.observed_expiries(nkey)))
    exp_set = set(expiries)

    def expiry_of(day: date) -> date | None:
        return next((e for e in expiries if e >= day), None)

    def share(day: date) -> float:
        return shares.get(day, v.default_overnight_share)

    def weights(day: date, expiry: date) -> list[float]:
        return gap_weights(day, expiry, cal.is_trading_day, weekend_gap_weight(v.weekend_variance_multiple,
                                                                                share(day)))

    tick = rcfg.shadow.option_tick_size
    st = cfg.strategies.strategies["vwap_ema"]
    mk = Market(expiry_of=expiry_of, gap_weights=weights, overnight_share=share, r=v.risk_free_rate,
                q=v.dividend_yield, strike_step=st.strike_selection.strike_step)
    gate = Gate(max_open=int(st.risk.max_open_trades), max_trades=int(st.risk.max_trades_per_day),
                cooldown_minutes=int(st.risk.loss_cooldown_minutes),
                max_consecutive_losses=int(st.risk.max_consecutive_losses),
                max_daily_loss=float(st.risk.max_daily_loss))
    rep = run_vwap_study(prepared, signals, mk=mk, fills=orb_study_fills(cfg, tick, lot),
                         rules=shadow_rules(cfg, tick)["vwap_ema"], gate=gate, is_expiry=lambda x: x in exp_set,
                         data=check, progress=lambda m: print(m, file=sys.stderr, flush=True))
    rep["calibration"] = calib
    rep["gate"] = dict(gate.__dict__)
    rep["known_issues"] = [
        "expiry calendar: 21 Oct 2025 (Diwali, Muhurat-only session) is treated as a weekly expiry because the "
        "daily session list contains the Muhurat session; the real expiry moved to Mon 20 Oct 2025. Affects the "
        "H5 expiry-day grouping (20 Oct counted as an ordinary day) and the option estimates' days to expiry on "
        "14-20 Oct 2025. Pre-existing (research.sessions, shared with E1); not fixed in this study."]
    trial = args.start is not None or args.end is not None
    rep["trial"] = {"start": str(args.start), "end": str(args.end)} if trial else None
    body = json.dumps(rep, indent=1, default=str)
    if not trial:
        store.save_report("s1_vwap_study", body)
    print(body if args.json else "\n".join(render_vwap_study(rep)))
    return 0


def _regime_context(cfg: BotConfig, rcfg: ResearchConfig, store: ResearchStore,
                    trading: sqlite3.Connection, history: list[Sample]) -> RegimeContext:
    nkey, vkey = rcfg.instruments.nifty_index_key, rcfg.instruments.india_vix_key
    checkpoints = [s for s in history if s.kind == "CHECKPOINT"]
    cache: dict[date, Cutoffs | None] = {}

    def cutoffs_for(day: date) -> Cutoffs | None:
        if day not in cache:
            try:
                cache[day] = fit_pulse([s.features for s in checkpoints if s.day < day],
                                       min_train=rcfg.regime.min_train)
            except ValueError:
                cache[day] = None
        return cache[day]

    def bars_for(day: date) -> dict[time, tuple[float, float, float, float]]:
        return index_minute_bars(trading, nkey, day) or store.minute_bars(nkey, day)

    def vix_at(at: datetime) -> float | None:
        q = store.last_archived_quote(vkey, _ms(at), kind="MKT", max_age_ms=120_000)
        if q is not None:
            return float(q["ltp"])
        bars = store.minute_closes(vkey, at - timedelta(minutes=5), at)
        return bars[-1][1] if bars else None

    nd = _nifty_daily(store, nkey, rcfg.forecast)
    vd = pd.read_sql("SELECT session_date, close FROM daily_candles WHERE instrument_key = ? AND complete = 1"
                     " ORDER BY session_date", store.con, params=(vkey,))
    daily = DailyHistory([date.fromisoformat(str(d)) for d in nd["session_date"]], nd["o"].tolist(),
                         nd["c"].tolist(), [date.fromisoformat(str(d)) for d in vd["session_date"]],
                         vd["close"].tolist())
    sessions = store.daily_sessions(nkey)
    cal = SessionCalendar.from_sessions(sessions, configured_holidays=cfg.settings.market_session.holidays)
    expiries = {e.expiry for e in weekly_expiries(sessions[0], max(sessions[-1], now_ist().date() + timedelta(days=14)),
                                                  rcfg.weekly_expiry_rules, cal,
                                                  observed=store.observed_expiries(nkey))} if sessions else set()
    latest = store.latest_report("regime_validation")
    kept = json.loads(latest).get("kept", []) if latest else []
    return RegimeContext(sample_settings(cfg, rcfg), rcfg.regime.regime_version, daily, expiries, bars_for, vix_at,
                         cutoffs_for, kept)


def _regime_validate(args: argparse.Namespace, cfg: BotConfig, rcfg: ResearchConfig, store: ResearchStore) -> int:
    samples = _history_samples(cfg, rcfg, store)
    if not samples:
        print("no NIFTY 1-minute history yet: run `python -m research history` first")
        return 1
    g = rcfg.regime
    rep = validate_hypotheses(samples, required_years=g.required_years, min_group=g.min_group,
                              min_train=g.min_train, n_boot=g.n_boot)
    rep["regime_version"] = g.regime_version
    rep["samples"] = {"CHECKPOINT": sum(1 for s in samples if s.kind == "CHECKPOINT"),
                      "ORB": sum(1 for s in samples if s.kind == "ORB"),
                      "from": str(samples[0].day), "to": str(samples[-1].day)}
    body = json.dumps(rep, indent=1, default=str)
    store.save_report("regime_validation", body)
    print(body if args.json else "\n".join(render_validation(rep)))
    return 0


def expected_option_contracts(cfg: BotConfig) -> int:
    """Option contracts the bot keeps subscribed: nearest expiry ATM +/- strike_band and,
    when recorded, the next expiry ATM +/- next_expiry_band (CE and PE each)."""
    rec = cfg.settings.market_recording
    n = 2 * (2 * cfg.settings.instruments.strike_band + 1)
    if rec.enabled and rec.next_expiry_band > 0:
        n += 2 * (2 * rec.next_expiry_band + 1)
    return n


def _data_quality(args: argparse.Namespace, cfg: BotConfig, rcfg: ResearchConfig, store: ResearchStore,
                  trading: sqlite3.Connection) -> int:
    q = rcfg.data_quality
    th = QualityThresholds(quote_interval_seconds=q.quote_interval_seconds, min_completeness=q.min_completeness,
                           max_gap_seconds=q.max_gap_seconds, long_gap_seconds=q.long_gap_seconds,
                           max_long_gaps=q.max_long_gaps, max_missing_share=q.max_missing_share,
                           abnormal_spread_pct=q.abnormal_spread_pct,
                           max_abnormal_spread_share=q.max_abnormal_spread_share,
                           stale_trade_seconds=q.stale_trade_seconds,
                           max_clock_offset_seconds=q.max_clock_offset_seconds,
                           edge_tolerance_seconds=q.edge_tolerance_seconds,
                           session_open=cfg.settings.market_session.market_open,
                           session_close=cfg.settings.market_session.market_close)
    index_key, vix_key = rcfg.instruments.nifty_index_key, rcfg.instruments.india_vix_key
    expected = args.expected_contracts or expected_option_contracts(cfg)
    days = sorted(set(args.day)) if args.day else recorded_days(trading, "option_quotes")
    if not days:
        print("no recorded quotes in the trading database yet")
        return 1
    reports = []
    for d in days:
        market = raw_quotes(trading, d, "market_quotes")
        futures = {str(r["instrument_key"]) for r in market} - {index_key, vix_key}
        rep = day_quality(d, raw_quotes(trading, d, "option_quotes"), market, recorded_signals(trading, d),
                          index_key=index_key, futures_keys=futures, vix_key=vix_key,
                          expected_option_contracts=expected, th=th)
        reports.append(rep)
        if not args.json:
            print("\n".join(render_text(rep)))
    streak = consecutive_clean(reports)
    summary = {"days": reports, "consecutive_clean": streak, "required": q.clean_sessions_required,
               "expected_option_contracts": expected}
    body = json.dumps(summary, indent=1, default=str)
    store.save_report("data_quality", body)
    if args.json:
        print(body)
    else:
        print(f"clean sessions in a row (most recent first): {streak} of {q.clean_sessions_required} required")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        rcfg = load_research_config()
        cfg = load_config()
    except (ConfigError, ValueError) as exc:
        print(f"configuration error: {exc}")
        return 2
    if cfg.mode is not TradingMode.PAPER:
        print("research runs only with TRADING_MODE=PAPER")
        return 2
    blocked = network_guard(args.command, during_session=getattr(args, "during_session", False), now=now_ist(),
                            window=rcfg.history.blocked_window)
    if blocked is not None:
        print(blocked)
        return 3
    store = ResearchStore.open(rcfg.resolve_store_path(cfg.project_root), forbidden=[cfg.database_path])
    try:
        return _dispatch(args, cfg, rcfg, store)
    finally:
        store.close()


def _dispatch(args: argparse.Namespace, cfg: BotConfig, rcfg: ResearchConfig, store: ResearchStore) -> int:
    cmd: str = args.command
    if cmd == "init":
        print(f"research database ready: {store.path}")
        return 0
    if cmd == "status":
        return _status(store)
    if cmd == "history":
        return _history(args, cfg, rcfg, store)
    if cmd == "calendar":
        return _calendar(args, cfg, rcfg, store)
    if cmd == "pcr-oi":
        return _pcr_oi(cfg, rcfg, store)
    if cmd == "pcr-oi-import":
        return _pcr_oi_import(args, cfg, rcfg, store)
    if cmd == "intraday-vol":
        return _intraday_vol(args, rcfg, store)
    if cmd == "regime-validate":
        return _regime_validate(args, cfg, rcfg, store)
    if cmd == "decision-report":
        return _decision_report(args, rcfg, store)
    if cmd == "orb-direction":
        return _orb_direction(args, cfg, rcfg, store)
    if cmd == "orb-study":
        return _orb_study(args, cfg, rcfg, store)
    if cmd == "vwap-study":
        return _vwap_study(args, cfg, rcfg, store)
    if cmd == "forecast":
        summary = run_build(store, rcfg, configured_holidays=cfg.settings.market_session.holidays, now=now_ist())
        for line in summary.lines():
            print(line)
        return 0 if summary.forecasts else 1
    if cmd == "report":
        if store.count("vol_forecasts") == 0:
            print("no forecast rows yet: run `python -m research forecast` first")
            return 1
        nkey = rcfg.instruments.nifty_index_key
        rep = full_report(store, nkey, rcfg.instruments.india_vix_key, block=rcfg.forecast.block_bootstrap,
                          close_flags=close_flags(store, nkey, rcfg.forecast))
        body = json.dumps(rep, indent=1, default=str)
        store.save_report("forecast_vs_reality", body)
        print(body if args.json else render_markdown(rep))
        return 0
    if cmd in ("summarize-quotes", "archive-quotes", "data-quality", "shadow", "variants"):
        try:
            trading = open_trading_db_readonly(cfg.database_path)
        except TradingDbUnavailableError as exc:
            print(exc)
            return 1
        try:
            if cmd == "summarize-quotes":
                for d, n in summarize_recorded_quotes(trading, store, now=now_ist, days=args.day).items():
                    print(f"{d}: {n} one-minute quote bars")
                return 0
            if cmd == "archive-quotes":
                for (d, kind), n in archive_recorded_quotes(trading, store, now=now_ist, days=args.day).items():
                    print(f"{d} {kind}: {n:,} raw quotes archived")
                return 0
            if cmd == "shadow":
                return _shadow(args, cfg, rcfg, store, trading)
            if cmd == "variants":
                return _variants(args, cfg, rcfg, store, trading)
            return _data_quality(args, cfg, rcfg, store, trading)
        finally:
            trading.close()

    async def smoke(source: ReadOnlySource) -> int:
        lines = await run_smoke(source, store, rcfg, now_ist)
        for line in lines:
            print(line.render())
        return 0 if all(line.ok for line in lines) else 1

    async def contracts(source: ReadOnlySource) -> int:
        got = await capture_contracts(source, store, rcfg.instruments.nifty_index_key, now_ist)
        print(f"{len(got)} NIFTY option contracts saved")
        return 0

    async def chains(source: ReadOnlySource) -> int:
        for r in await snapshot_chains(source, store, rcfg.instruments.nifty_index_key, rcfg.chain, now_ist):
            print(f"{r.expiry}: " + (f"ERROR {r.error}" if r.error else f"{r.rows} rows, spot {r.spot}"))
        return 0

    async def schedule(source: ReadOnlySource) -> int:
        def report(at: datetime, res: list[SnapshotResult] | str) -> None:
            if isinstance(res, str):
                print(f"{at:%H:%M} ERROR {res}", flush=True)
                return
            print(f"{at:%H:%M} " + "; ".join(f"{r.expiry}: " + (f"ERROR {r.error}" if r.error else f"{r.rows} rows")
                                             for r in res), flush=True)

        taken = await run_chain_schedule(
            rcfg.chain.schedule, now=now_ist, sleep=asyncio.sleep, report=report,
            take=lambda: snapshot_chains(source, store, rcfg.instruments.nifty_index_key, rcfg.chain, now_ist))
        print(f"{taken} scheduled snapshot set(s) taken today")
        return 0

    jobs: dict[str, Callable[[ReadOnlySource], Awaitable[int]]] = {
        "smoke": smoke, "contracts": contracts, "chain-snapshot": chains, "chain-schedule": schedule}
    return asyncio.run(_with_source(cfg, rcfg, jobs[cmd]))


if __name__ == "__main__":
    sys.exit(main())
