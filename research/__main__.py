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
    day-filter-study   Study S7: no-trade day filter (train 2022-24, test 2025-26) + ORB false breakouts; JSON stored
    day-gate --day D   Study S7 shadow gate: ALLOW / SKIP per strategy for one stored session (never blocks a trade)
    breakout-strength-study  Study S8: weak vs strong ORB breakouts (train 2022-24, test 2025-26); JSON stored
    s9                 Study S9: honest ML direction test (validation stage; --final runs the 2026 TEST once)
    s10                Study S10: five rule changes vs the current rules (docs/research/S10-prereg.md)
    pricer-check       Study T1: the research option pricer vs archived option mids by DTE / moneyness; JSON stored
    mc-drawdown        Study T2: Monte Carlo drawdowns of assumed premium-selling shapes (synthetic); JSON stored
    tbs-shadow [--v3|--v2|--v1]  TBS S1 (09:20 iron fly) / S2 (13:30 far-OTM) SHADOW, tbs.v4 per 1 lot; no orders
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
import bisect
import json
import math
import sqlite3
import sys
import time as clock
from collections import Counter
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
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
from research.audit.data_quality import CoreBand, QualityThresholds, consecutive_clean, day_quality, render_text
from research.breakout_strength.study import SRow
from research.breakout_strength.study import render_text as render_breakout_strength
from research.breakout_strength.study import run as run_breakout_strength
from research.collect.archive import archive_recorded_quotes
from research.collect.chain import SnapshotResult, capture_contracts, run_chain_schedule, snapshot_chains
from research.collect.history import BulkDownloadBlockedError, download_daily, download_minutes, ensure_outside_window
from research.collect.pcr_oi import PcrOiRefusedError, PcrOiSummary, download_pcr_oi, import_saved
from research.collect.quotes import summarize_recorded_quotes
from research.config import (
    BlockedWindow,
    DataQualitySection,
    ForecastSection,
    RecordingPeriod,
    ResearchConfig,
    load_research_config,
)
from research.day_filter.conditions import TERCILE_CONDITIONS, Cuts, DayFeatures, day_features, minutes_of, tercile_cuts
from research.day_filter.conditions import buckets as day_buckets
from research.day_filter.false_breakouts import HORIZONS as FB_HORIZONS
from research.day_filter.false_breakouts import Breakout, back_inside, history_report, recorded_report
from research.day_filter.gate import FilterSpec
from research.day_filter.gate import decide as decide_gate
from research.day_filter.gate import render as render_gate
from research.day_filter.registration import CONDITIONS as S7_CONDITIONS
from research.day_filter.registration import STUDY_S7, STUDY_S7_V1, TRAIN_YEARS
from research.day_filter.study import TradeRow
from research.day_filter.study import render_text as render_day_filter
from research.day_filter.study import run as run_day_filter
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
from research.montecarlo.simulate import render as render_mc
from research.montecarlo.simulate import run as run_mc
from research.orb_study.data import (
    LAST_BAR,
    SQUARE_OFF_BAR,
    Session,
    bar_close,
    bar_index,
    bar_start,
    data_check,
    exclusion_reason,
    make_session,
)
from research.orb_study.options import Fills, Market, Pricer, approx_long_atm, our_exit_long
from research.orb_study.registration import STUDY_E1
from research.orb_study.setups import Entry, our_entries
from research.orb_study.study import Limits
from research.orb_study.study import render_text as render_orb_study
from research.orb_study.study import run as run_orb_study
from research.pricer_check.registration import CHECKPOINTS as T1_CHECKPOINTS
from research.pricer_check.registration import FIRST_SESSION as T1_FIRST
from research.pricer_check.registration import LAST_SESSION as T1_LAST
from research.pricer_check.registration import OPTION_QUOTE_MAX_AGE_S as T1_OPTION_AGE
from research.pricer_check.registration import SPOT_MAX_AGE_S as T1_SPOT_AGE
from research.pricer_check.registration import VIX_MAX_AGE_S as T1_VIX_AGE
from research.pricer_check.study import Sample as PricerSample
from research.pricer_check.study import atm_strike, quote_ok
from research.pricer_check.study import moneyness as t1_moneyness
from research.pricer_check.study import render as render_pricer_check
from research.pricer_check.study import run as run_pricer_check
from research.regime.orb import OrbRule
from research.regime.pulse import Cutoffs
from research.regime.pulse import fit as fit_pulse
from research.regime.regime import RegimeSettings
from research.regime.samples import DailyHistory, Sample, SampleSettings, build_samples
from research.regime.shadow import RegimeContext, regime_rows
from research.regime.validate import evaluate as validate_hypotheses
from research.regime.validate import render_text as render_validation
from research.reports.forecast_report import render_markdown
from research.s9.features import DecisionRow as S9Row
from research.s9.features import decision_rows as s9_decision_rows
from research.s9.study import Dataset, final_stage, validation_stage
from research.s9.study import render_markdown as render_s9
from research.s10 import registration as S10
from research.s10.data import clip_to_session as s10_clip
from research.s10.engine import Candidate as S10Candidate
from research.s10.engine import Limits as S10Limits
from research.s10.engine import Outcome as S10Outcome
from research.s10.engine import Policy as S10Policy
from research.s10.engine import RunResult as S10RunResult
from research.s10.engine import run as s10_run
from research.s10.engine import size_qty as s10_size
from research.s10.exits import BREAKEVEN_STOP as S10_BREAKEVEN_STOP
from research.s10.exits import Prepared as S10Prepared
from research.s10.exits import prepare as s10_prepare
from research.s10.exits import resim_quotes as s10_resim
from research.s10.exits import walk_estimated as s10_walk
from research.s10.study import build as s10_build
from research.s10.study import render_markdown as s10_render
from research.sessions import SessionCalendar, weekly_expiries
from research.shadow.calibrate import ActualTrade
from research.shadow.evidence import VolContext, evidence_rows, gap_weights, weekend_gap_weight
from research.shadow.report import evidence_summary, render_decisions, render_evidence, render_regime, summarize
from research.shadow.report import render_text as render_shadow
from research.shadow.rules import Levels, TradeRules
from research.shadow.run import SESSION_CLOSE as SHADOW_SESSION_CLOSE
from research.shadow.run import ShadowInputs, evaluate
from research.shadow.signals import from_log_records, from_table_rows, merge, parse_log_lines
from research.shadow.simulate import Contract, Quote, select_contract
from research.shadow.simulate import simulate as shadow_simulate
from research.shadow.variant_rules import VARIANTS_VERSION
from research.shadow.variants import VariantInputs, variant_a, variant_b
from research.shadow.variants import render_text as render_variants
from research.shadow.variants import report as variants_report
from research.smoke import run_smoke
from research.sources import ReadOnlyAnalyticsSource, ReadOnlySource
from research.store import ResearchStore
from research.tbs_shadow.registration import FIRST_SESSION as TBS_FIRST
from research.tbs_shadow.registration import STRIKE_STEP as TBS_STRIKE_STEP
from research.tbs_shadow.simulate import Chain as TbsChain
from research.tbs_shadow.simulate import Q as TbsQ
from research.tbs_shadow.simulate import Series as TbsSeries
from research.tbs_shadow.simulate import render as render_tbs
from research.tbs_shadow.simulate import run as run_tbs
from research.tbs_shadow.v2 import render as render_tbs_v2
from research.tbs_shadow.v2 import run as run_tbs_v2
from research.tbs_shadow.v3 import render as render_tbs_v3
from research.tbs_shadow.v3 import run as run_tbs_v3
from research.tbs_shadow.v4 import render as render_tbs_v4
from research.tbs_shadow.v4 import run as run_tbs_v4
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
from research.vwap_study.exits import BOT as S1_BOT_EXIT
from research.vwap_study.exits import simulate as s1_simulate
from research.vwap_study.registration import STUDY_S1
from research.vwap_study.signals import Candle5, VwapEmaRule, five_minute_candles, vwap_ema_signals
from research.vwap_study.study import Gate, entry_of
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
                    help="option contracts the bot kept subscribed, for every day (default: per day, from "
                         "research.yaml data_quality.recording_history and the bot configuration)")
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
    dfs = sub.add_parser("day-filter-study")
    dfs.add_argument("--json", action="store_true", help="print JSON instead of text")
    dfs.add_argument("--registered-v1", action="store_true",
                     help="reproduce the s7.v1 run (its broader expiry correction); stored as s7_day_filter_study_v1")
    sub.add_parser("breakout-strength-study").add_argument("--json", action="store_true",
                                                           help="print JSON instead of text")
    s9 = sub.add_parser("s9")
    s9.add_argument("--json", action="store_true", help="print JSON instead of the Markdown report")
    s9.add_argument("--final", action="store_true",
                    help="run the pre-registered 2026 TEST (once: refused when a final S9 result is stored)")
    sub.add_parser("s10").add_argument("--json", action="store_true", help="print JSON instead of the Markdown report")
    sub.add_parser("mc-drawdown").add_argument("--json", action="store_true", help="print JSON instead of text")
    sub.add_parser("pricer-check").add_argument("--json", action="store_true", help="print JSON instead of text")
    tbs = sub.add_parser("tbs-shadow")
    tbs.add_argument("--json", action="store_true", help="print JSON instead of text")
    old = tbs.add_mutually_exclusive_group()
    old.add_argument("--v1", action="store_true", help="reproduce tbs.v1 (Rs 1,000 budget gate) instead of tbs.v4")
    old.add_argument("--v2", action="store_true", help="reproduce tbs.v2 (S1b stop with costs) instead of tbs.v4")
    old.add_argument("--v3", action="store_true", help="reproduce tbs.v3 (five variants, no S1c) instead of tbs.v4")
    gate = sub.add_parser("day-gate")
    gate.add_argument("--day", type=date.fromisoformat, required=True, help="a session stored in the research store")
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


S9_FINAL_REPORT = "s9_final"


def _s9_rows(cfg: BotConfig, rcfg: ResearchConfig, store: ResearchStore, *, before: date | None
             ) -> tuple[list[S9Row], list[dict[str, str]], dict[str, int], dict[date, Session], Market]:
    """S9 decision rows of every used session before ``before`` (PREREGISTRATION.md sections 2, 4, 5)."""
    nkey, vkey = rcfg.instruments.nifty_index_key, rcfg.instruments.india_vix_key
    q = ("SELECT start_time, open, high, low, close FROM minute_candles WHERE instrument_key = ? AND"
         " interval_minutes = 1 AND complete = 1 AND start_time < ? ORDER BY start_time")
    limit = f"{before.isoformat()}T00:00" if before is not None else "9999"
    day_bars: dict[date, dict[time, tuple[float, float, float, float]]] = {}
    for st, o, h, lo, c in store.con.execute(q, (nkey, limit)):
        t = datetime.fromisoformat(str(st))
        if time(9, 15) <= t.time() <= time(15, 29):  # stray pre-open / post-close bars are clipped first
            day_bars.setdefault(t.date(), {})[t.time()] = (float(o), float(h), float(lo), float(c))
    vix_bars: dict[date, dict[time, float]] = {}
    for st, _o, _h, _lo, c in store.con.execute(q, (vkey, limit)):
        t = datetime.fromisoformat(str(st))
        vix_bars.setdefault(t.date(), {})[t.time()] = float(c)
    min_bars = int(STUDY_E1["data"]["session"]["min_bars"])
    flagged = close_flags(store, nkey, rcfg.forecast)
    daily = _nifty_daily(store, nkey, rcfg.forecast)  # a flagged close is already the 15:29 one-minute close
    closes = {d: float(c) for d, c in zip(daily["session_date"], daily["c"], strict=True)}
    close_days = sorted(closes)
    vd = pd.read_sql("SELECT session_date, close FROM daily_candles WHERE instrument_key = ? AND complete = 1"
                     " ORDER BY session_date", store.con, params=(vkey,))
    vix_close = {date.fromisoformat(str(x)): float(c) for x, c in zip(vd["session_date"], vd["close"], strict=True)}
    vix_days = sorted(vix_close)

    def before_day(days: list[date], values: dict[date, float], day: date) -> float | None:
        i = bisect.bisect_left(days, day)
        return values[days[i - 1]] if i > 0 else None

    sessions = store.daily_sessions(nkey)
    cal = SessionCalendar.from_sessions(sessions, configured_holidays=cfg.settings.market_session.holidays)
    v = rcfg.volatility
    shares = trailing_overnight_shares(daily, lookback=v.overnight_lookback_sessions,
                                       reliable_from=rcfg.forecast.reliable_open_from,
                                       default=v.default_overnight_share)
    last = max(day_bars) if day_bars else date.today()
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

    orb = cfg.strategies.strategies["orb_options"]
    mk = Market(expiry_of=expiry_of, gap_weights=weights, overnight_share=share, r=v.risk_free_rate,
                q=v.dividend_yield, strike_step=orb.strike_selection.strike_step)
    rows: list[S9Row] = []
    skipped: list[dict[str, str]] = []
    dropped = {"points": 0, "sessions_without_inputs": 0}
    prepared: dict[date, Session] = {}
    for day in sorted(day_bars):
        why = exclusion_reason(day_bars[day], min_bars=min_bars)
        if why is None and day in flagged:
            why = "close-check: flagged Upstox daily close"
        if why is not None:
            skipped.append({"day": str(day), "reason": why})
            continue
        vprev = before_day(vix_days, vix_close, day)
        s = make_session(day, day_bars[day], vix_bars.get(day), vprev)
        exp = expiry_of(day)
        dte = len(weights(day, exp)) if exp is not None else None
        got, n_drop = s9_decision_rows(s, prev_close=before_day(close_days, closes, day), vix_prev_close=vprev, dte=dte)
        if not got:
            dropped["sessions_without_inputs"] += 1
        dropped["points"] += n_drop
        rows += got
        prepared[day] = s
    return rows, skipped, dropped, prepared, mk


def _s9(args: argparse.Namespace, cfg: BotConfig, rcfg: ResearchConfig, store: ResearchStore) -> int:
    """Study S9 (research/s9/PREREGISTRATION.md). Without --final, 2026 rows are never loaded."""
    final = bool(args.final)
    if final and store.latest_report(S9_FINAL_REPORT) is not None:
        print("the S9 2026 TEST has already been run once (stored report s9_final); it is not run again")
        return 1
    test_from = date(2026, 1, 1)
    rows, skipped, dropped, sessions, mk = _s9_rows(cfg, rcfg, store, before=None if final else test_from)
    if not rows:
        print("no NIFTY 1-minute history yet: run `python -m research history` first")
        return 1
    data = Dataset.of([r for r in rows if r.day < test_from])
    if final:
        fills = orb_study_fills(cfg, rcfg.shadow.option_tick_size, int(STUDY_E1["data"]["lot_size"]))

        def trade_net(r: S9Row, direction: int) -> float | None:
            s = sessions[r.day]
            p = Pricer(s, r.m, mk)
            if not p.ok:
                return None
            e = Entry("s9", 0, r.day, r.m, direction, r.spot, r.spot, r.spot, float(s.o[0]))
            return float(approx_long_atm(e, direction * r.ret30, p, fills)["net"])

        rep = final_stage(data, Dataset.of([r for r in rows if r.day >= test_from]), trade_net,
                          skipped=skipped, dropped=dropped)
    else:
        rep = validation_stage(data, skipped=skipped, dropped=dropped)
    body = json.dumps(rep, indent=1, default=str)
    store.save_report(S9_FINAL_REPORT if final else "s9_validation", body)
    print(body if args.json else render_s9(rep), end="" if not args.json else "\n")
    return 0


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


@dataclass
class _S7Inputs:
    """Everything study S7 needs from the stores (research store; trading database read-only only for step 2)."""

    used: list[date]
    sessions: dict[date, Session]
    day_bars: dict[date, dict[time, tuple[float, float, float, float]]]
    features: dict[date, DayFeatures]
    cuts: Cuts
    buckets: dict[date, dict[str, str | None]]
    mk: Market
    expiry_corrections: list[str]
    check: dict[str, Any]


def _s7_inputs(cfg: BotConfig, rcfg: ResearchConfig, store: ResearchStore, *,
               v1_expiry_rule: bool = False) -> _S7Inputs | None:
    """Sessions, close-checked previous closes, the corrected expiry calendar, day features and the training cuts.
    ``v1_expiry_rule`` reproduces the s7.v1 run (every excluded session moved its expiry; see the amendment)."""
    nkey, vkey = rcfg.instruments.nifty_index_key, rcfg.instruments.india_vix_key
    day_bars = _index_minutes(store, nkey, None, None)
    vix_bars = {dd: {t: b[3] for t, b in bars.items()} for dd, bars in _index_minutes(store, vkey, None, None).items()}
    if not day_bars:
        return None
    d = STUDY_S7["data"]
    min_bars = int(STUDY_E1["data"]["session"]["min_bars"])
    assert "370" in d["session_rule"]
    all_sessions = store.daily_sessions(nkey)
    cal = SessionCalendar.from_sessions(all_sessions, configured_holidays=cfg.settings.market_session.holidays)
    used = [day for day in sorted(day_bars) if exclusion_reason(day_bars[day], min_bars=min_bars) is None]
    used_set = set(used)
    first, last = min(day_bars), max(day_bars)
    hol = [h for y in range(first.year, last.year + 1) for h in cal.holidays_in(y) if first <= h <= last]
    check = data_check(day_bars, vix_bars, min_bars=min_bars, weekday_holidays=hol)
    # daily closes ONLY through the daily-close check (a flagged close never reaches this study)
    nd = _nifty_daily(store, nkey, rcfg.forecast)
    closes = sorted((dd, float(c)) for dd, c in zip(nd["session_date"], nd["c"], strict=True))
    vd = pd.read_sql("SELECT session_date, close FROM daily_candles WHERE instrument_key = ? AND complete = 1"
                     " ORDER BY session_date", store.con, params=(vkey,))
    vix_close = sorted((date.fromisoformat(str(x)), float(c)) for x, c in zip(vd["session_date"], vd["close"],
                                                                               strict=True))

    def before(series: list[tuple[date, float]], day: date) -> float | None:
        i = bisect.bisect_left(series, (day, -math.inf))
        return series[i - 1][1] if i else None

    raw = sorted(e.expiry for e in weekly_expiries(all_sessions[0], last + timedelta(days=14),
                                                   rcfg.weekly_expiry_rules, cal,
                                                   observed=store.observed_expiries(nkey)))
    expiries, corrections = [], []
    def short(day: date) -> bool:  # fewer than min_bars bars inside 09:15-15:29 (Muhurat), not a stray bar
        return sum(1 for t in day_bars[day] if time(9, 15) <= t <= time(15, 29)) < min_bars

    for e in raw:  # s7.v2: an expiry on a SHORT session (Muhurat) moves to the previous full session
        if e in day_bars and e not in used_set and (v1_expiry_rule or short(e)):
            prev = [x for x in used if x < e][-1:]
            if prev:
                corrections.append(f"{e} -> {prev[0]} ({exclusion_reason(day_bars[e], min_bars=min_bars)})")
                expiries.append(prev[0])
                continue
        expiries.append(e)
    expiries = sorted(set(expiries))
    exp_set = set(expiries)
    v = rcfg.volatility
    shares = trailing_overnight_shares(nd, lookback=v.overnight_lookback_sessions,
                                       reliable_from=rcfg.forecast.reliable_open_from,
                                       default=v.default_overnight_share)

    def expiry_of(day: date) -> date | None:
        return next((e for e in expiries if e >= day), None)

    def share(day: date) -> float:
        return shares.get(day, v.default_overnight_share)

    def weights(day: date, expiry: date) -> list[float]:
        return gap_weights(day, expiry, cal.is_trading_day, weekend_gap_weight(v.weekend_variance_multiple,
                                                                                share(day)))

    orb = cfg.strategies.strategies["orb_options"]
    mk = Market(expiry_of=expiry_of, gap_weights=weights, overnight_share=share, r=v.risk_free_rate,
                q=v.dividend_yield, strike_step=orb.strike_selection.strike_step)
    settings = sample_settings(cfg, rcfg)
    sessions: dict[date, Session] = {}
    features: dict[date, DayFeatures] = {}
    for day in used:
        pv = before(vix_close, day)
        s = make_session(day, day_bars[day], vix_bars.get(day), pv)
        sessions[day] = s
        features[day] = day_features(s, before(closes, day), pv, is_expiry=day in exp_set, settings=settings)
    train = [features[x] for x in used if x.year in TRAIN_YEARS]
    terc = {c: tercile_cuts([f.value(c) for f in train]) for c in TERCILE_CONDITIONS}
    pcut: Cutoffs | None = fit_pulse([f.pulse_features for f in train if f.pulse_features],
                                     min_train=rcfg.regime.min_train)
    cuts = Cuts(terc, pcut)
    return _S7Inputs(used, sessions, day_bars, features, cuts, {x: day_buckets(features[x], cuts) for x in used},
                     mk, corrections, check)


def _s7_recorded(cfg: BotConfig, rcfg: ResearchConfig, store: ResearchStore,
                 strength_cuts: Sequence[float] | None) -> dict[str, Any]:
    """Step 2 on recorded data: orb_options signals since 12 Nov 2026 on the bot's NIFTY 1-minute candles
    (trading database, read-only), and shadow variant B / D2 ORB outcomes so far (research store)."""
    nkey = rcfg.instruments.nifty_index_key
    try:
        trading = open_trading_db_readonly(cfg.database_path)
    except TradingDbUnavailableError as exc:
        return {"error": str(exc)}
    try:
        sigs = trading.execute("SELECT candle_end, option_type, underlying_price FROM signals"
                               " WHERE strategy_id = 'orb_options' ORDER BY candle_end").fetchall()
        days = sorted({datetime.fromisoformat(str(r["candle_end"])).date() for r in sigs})
        bars: dict[date, dict[time, tuple[float, float, float]]] = {}
        for dd in days:
            lo_, hi_ = datetime.combine(dd, time(0, 0)).isoformat(), datetime.combine(dd, time(23, 59)).isoformat()
            for r in trading.execute("SELECT start_time, high, low, close FROM candles WHERE instrument_key = ? AND"
                                     " timeframe_minutes = 1 AND substr(start_time, 1, 16) >= ? AND"
                                     " substr(start_time, 1, 16) <= ? ORDER BY start_time",
                                     (nkey, lo_[:16], hi_[:16])):
                t = datetime.fromisoformat(str(r["start_time"]))
                bars.setdefault(dd, {})[t.time().replace(second=0, microsecond=0, tzinfo=None)] = (
                    float(r["high"]), float(r["low"]), float(r["close"]))
    finally:
        trading.close()
    rows: list[Breakout] = []
    skipped: list[str] = []
    for r in sigs:
        end = datetime.fromisoformat(str(r["candle_end"]))
        dd, b = end.date(), bars.get(end.date(), {})
        rng = [b.get((datetime.combine(dd, time(9, 15)) + timedelta(minutes=k)).time()) for k in range(15)]
        if any(x is None for x in rng):
            skipped.append(f"{end:%Y-%m-%d %H:%M} incomplete 09:15-09:29 range in the recorded candles")
            continue
        full = [x for x in rng if x is not None]
        hi, lo = max(x[0] for x in full), min(x[1] for x in full)
        last = b.get((end - timedelta(minutes=1)).time().replace(tzinfo=None))
        close = float(last[2]) if last else float(r["underlying_price"])
        fb = {}
        for h in FB_HORIZONS:
            cl = [b.get((end + timedelta(minutes=k)).time().replace(tzinfo=None)) for k in range(h)]
            fb[h] = back_inside([x[2] if x else math.nan for x in cl], hi, lo)
        rows.append(Breakout(dd, 1 if str(r["option_type"]) == "CE" else -1, close, hi, lo, fb))
    rep = recorded_report(rows, strength_cuts)
    rep["skipped"] = skipped
    vb = store.con.execute("SELECT day, status, before_registration, net FROM shadow_variants WHERE variant ="
                           " 'B_RETEST30_LONG_ATM' ORDER BY day").fetchall()
    d2 = store.con.execute("SELECT substr(candle_end, 1, 10) AS day, status, net FROM shadow_outcomes WHERE"
                           " strategy_id = 'orb_options' ORDER BY candle_end").fetchall()

    def tot(xs: list[Any]) -> dict[str, Any]:
        filled = [float(x["net"]) for x in xs if str(x["status"]) == "FILLED" and x["net"] is not None]
        return {"rows": len(xs), "filled": len(filled), "net_total": round(sum(filled), 2),
                "mean_net": round(sum(filled) / len(filled), 2) if filled else None,
                "first_day": str(xs[0]["day"]) if xs else None, "last_day": str(xs[-1]["day"]) if xs else None}

    rep["variant_b"] = {**tot(list(vb)), "before_registration": sum(1 for x in vb if x["before_registration"]),
                        "rows_by_day": [{"day": str(x["day"]), "status": str(x["status"]), "net": x["net"]}
                                        for x in vb]}
    rep["d2_orb"] = tot(list(d2))
    return rep


def _s7_trades(cfg: BotConfig, rcfg: ResearchConfig, inp: _S7Inputs) -> tuple[list[TradeRow], list[Breakout],
                                                                               dict[str, Any]]:
    """E1 ORB (H4) and S1 VWAP+EMA (H1 b) trades, reused unchanged; every ORB entry as a breakout too."""
    tick = rcfg.shadow.option_tick_size
    lot = int(STUDY_S7["data"]["lot_size"])
    fills = orb_study_fills(cfg, tick, lot)
    rules = shadow_rules(cfg, tick)
    orb_rule = sample_settings(cfg, rcfg).orb
    rows: list[TradeRow] = []
    breaks: list[Breakout] = []
    refused: dict[str, dict[str, int]] = {"ORB": {}, "VWAP_EMA": {}}

    def refuse(s: str, why: str) -> None:
        refused[s][why] = refused[s].get(why, 0) + 1

    for day in inp.used:
        s = inp.sessions[day]
        for e in our_entries(s, orb_rule, IST):
            fb = {h: back_inside([float(x) for x in s.c[e.m + 1:min(e.m + h, LAST_BAR) + 1]], e.hi, e.lo)
                  for h in FB_HORIZONS}
            p = Pricer(s, e.m, inp.mk)
            t = our_exit_long(s, e, p, fills, rules["orb_options"]) if p.ok else "NO_PRICER"
            if isinstance(t, str):
                refuse("ORB", t)
            else:
                rows.append(TradeRow("ORB", day, minutes_of(bar_close(e.m)), float(t.net)))
            breaks.append(Breakout(day, e.direction, e.spot, e.hi, e.lo, fb, inp.buckets[day].get("C1_GAP"),
                                   None if isinstance(t, str) else float(t.net)))
    signals = vwap_ema_signals(_proxy_candles(inp.day_bars, inp.used), vwap_rule(cfg, volume_filter=False))
    for g in signals:
        s = inp.sessions[g.day]
        e = entry_of(g, s)
        p = Pricer(s, e.m, inp.mk)
        t = s1_simulate(s, e, p, fills, rules["vwap_ema"], S1_BOT_EXIT) if p.ok else "NO_PRICER"
        if isinstance(t, str):
            refuse("VWAP_EMA", t)
        else:
            rows.append(TradeRow("VWAP_EMA", g.day, minutes_of(bar_close(e.m)), float(t.net)))
    return rows, breaks, refused


def _day_filter_study(args: argparse.Namespace, cfg: BotConfig, rcfg: ResearchConfig, store: ResearchStore) -> int:
    """Study S7 (design STUDY_S7 s7.v1): bucket tables, filter choice on 2022-2024, one test on 2025-2026, ORB
    false breakouts on history and on the recorded signals."""
    v1 = bool(getattr(args, "registered_v1", False))
    inp = _s7_inputs(cfg, rcfg, store, v1_expiry_rule=v1)
    if inp is None:
        print("no NIFTY 1-minute history yet: run `python -m research history` first")
        return 1
    rows, breaks, refused = _s7_trades(cfg, rcfg, inp)
    cuts = {"terciles_train": {c: [round(x, 5) for x in v] for c, v in inp.cuts.terciles.items()},
            "pulse_train_samples": inp.cuts.pulse.n_train if inp.cuts.pulse else None}
    rep = run_day_filter(rows, inp.buckets, cuts=cuts, data=inp.check,
                         version=STUDY_S7_V1["version"] if v1 else STUDY_S7["version"])
    rep["refused"] = refused
    rep["expiry_corrections"] = inp.expiry_corrections
    flagged = close_flags(store, rcfg.instruments.nifty_index_key, rcfg.forecast)
    rep["flagged_daily_closes_not_used"] = [f.line() for f in flagged.values()]
    rep["bucket_days"] = {c: {b or "UNKNOWN": sum(1 for x in inp.buckets.values() if x.get(c) == b)
                              for b in (*bs, None)} for c, (_, bs) in S7_CONDITIONS.items()}
    fb = history_report(breaks)
    rep["false_breakouts_history"] = fb
    rep["false_breakouts_recorded"] = _s7_recorded(cfg, rcfg, store, fb.get("strength_cuts_train"))
    body = json.dumps(rep, indent=1, default=str)
    store.save_report("s7_day_filter_study_v1" if v1 else "s7_day_filter_study", body)
    print(body if args.json else "\n".join(render_day_filter(rep)))
    return 0


def _breakout_strength_study(args: argparse.Namespace, cfg: BotConfig, rcfg: ResearchConfig,
                             store: ResearchStore) -> int:
    """Study S8 (design STUDY_S8 s8.v1): the S7 v2 ORB trades by breakout strength."""
    inp = _s7_inputs(cfg, rcfg, store)
    if inp is None:
        print("no NIFTY 1-minute history yet: run `python -m research history` first")
        return 1
    tick = rcfg.shadow.option_tick_size
    fills = orb_study_fills(cfg, tick, int(STUDY_S7["data"]["lot_size"]))
    rules = shadow_rules(cfg, tick)["orb_options"]
    orb_rule = sample_settings(cfg, rcfg).orb
    rows: list[SRow] = []
    refused = 0
    for day in inp.used:
        s = inp.sessions[day]
        for e in our_entries(s, orb_rule, IST):
            p = Pricer(s, e.m, inp.mk)
            t = our_exit_long(s, e, p, fills, rules) if p.ok else "NO_PRICER"
            if isinstance(t, str):
                refused += 1
                continue
            width = e.hi - e.lo
            strength = ((e.spot - e.hi) if e.direction > 0 else (e.lo - e.spot)) / width if width > 0 else None
            fb = {h: back_inside([float(x) for x in s.c[e.m + 1:min(e.m + h, LAST_BAR) + 1]], e.hi, e.lo)
                  for h in FB_HORIZONS}
            rows.append(SRow(day, float(t.net), strength, fb))
    rep = run_breakout_strength(rows, data={"sessions": len(inp.used), "refused_premium_band": refused,
                                            "expiry_corrections": inp.expiry_corrections})
    body = json.dumps(rep, indent=1, default=str)
    store.save_report("s8_breakout_strength_study", body)
    print(body if args.json else "\n".join(render_breakout_strength(rep)))
    return 0


def s10_limits(cfg: BotConfig) -> S10Limits:
    """The bot's day rules as plain values (the strictest of each strategy's and the per-strategy limits, as the
    daily loss guard and the risk manager combine them)."""
    rk = cfg.risk
    sts = list(cfg.strategies.strategies.values())
    return S10Limits(
        risk_per_trade=min([rk.per_trade.max_risk_per_trade] + [s.sizing.risk_per_trade for s in sts]),
        strategy_daily_loss=min([rk.per_strategy.max_daily_loss] + [s.risk.max_daily_loss for s in sts]),
        max_trades_per_day=min([rk.per_strategy.max_trades_per_day] + [s.risk.max_trades_per_day for s in sts]),
        max_open_per_strategy=min([rk.per_strategy.max_open_trades] + [s.risk.max_open_trades for s in sts]),
        cooldown_minutes=max([rk.per_strategy.loss_cooldown_minutes] + [s.risk.loss_cooldown_minutes for s in sts]),
        max_consecutive_losses=min([rk.per_strategy.max_consecutive_losses]
                                   + [s.risk.max_consecutive_losses for s in sts]),
        global_daily_loss=rk.global_.max_daily_loss, max_open_global=rk.global_.max_open_trades,
        capital=min([rk.capital.per_strategy_capital] + [s.allocated_capital for s in sts]))


@dataclass
class _S10History:
    sessions: dict[date, Session]
    mk: Market
    mk_next: Market
    skipped: dict[str, str]
    corrections: list[str]
    stray_bars: dict[str, int]


def _s10_history(cfg: BotConfig, rcfg: ResearchConfig, store: ResearchStore) -> _S10History | None:
    """2022-2025 and 2026-12-18 on: sessions and the expiry calendar. S9's TEST period (2026-01-01 .. 2026-12-17)
    of the 1-minute history is never loaded."""
    nkey, vkey = rcfg.instruments.nifty_index_key, rcfg.instruments.india_vix_key
    day_bars: dict[date, dict[time, tuple[float, float, float, float]]] = {}
    vix_bars: dict[date, dict[time, float]] = {}
    raw_bars: dict[date, dict[time, tuple[float, float, float, float]]] = {}
    for a, b in ((S10.VERDICT_FROM, S10.VERDICT_TO), (S10.AFTER_S9_FROM, None)):
        raw_bars.update(_index_minutes(store, nkey, a, b))
        vix_bars.update({dd: {t: x[3] for t, x in s10_clip(bars).items()}
                         for dd, bars in _index_minutes(store, vkey, a, b).items()})
    stray = {dd.isoformat(): len(bars) - len(s10_clip(bars)) for dd, bars in raw_bars.items()
             if len(s10_clip(bars)) != len(bars)}
    for dd, bars in raw_bars.items():  # registration section 3: bars outside 09:15-15:29 are ignored first
        day_bars[dd] = s10_clip(bars)
        if not day_bars[dd]:
            day_bars[dd] = bars  # nothing inside the session (e.g. Muhurat): kept as is, so it is excluded below
    if not day_bars:
        return None
    assert not any(S10.S9_TEST_FROM <= dd <= S10.S9_TEST_TO for dd in day_bars), "S9 TEST history loaded"
    min_bars = int(STUDY_E1["data"]["session"]["min_bars"])
    flagged = close_flags(store, nkey, rcfg.forecast)
    used: list[date] = []
    skipped: dict[str, str] = {}
    for dd in sorted(day_bars):
        why = exclusion_reason(day_bars[dd], min_bars=min_bars)
        if why is None and dd in flagged:
            why = "close-check: flagged Upstox daily close"
        if why is None:
            used.append(dd)
        else:
            skipped[dd.isoformat()] = why
    all_sessions = store.daily_sessions(nkey)
    cal = SessionCalendar.from_sessions(all_sessions, configured_holidays=cfg.settings.market_session.holidays)
    raw = sorted(e.expiry for e in weekly_expiries(all_sessions[0], max(day_bars) + timedelta(days=21),
                                                   rcfg.weekly_expiry_rules, cal,
                                                   observed=store.observed_expiries(nkey)))
    used_set = set(used)
    expiries: list[date] = []
    corrections: list[str] = []
    for e in raw:  # as S7 v2 / S8: an expiry on a SHORT session (Muhurat) moves to the previous full session
        short = e in day_bars and sum(1 for t in day_bars[e] if time(9, 15) <= t <= time(15, 29)) < min_bars
        if e in day_bars and e not in used_set and short:
            prev = [x for x in used if x < e][-1:]
            if prev:
                corrections.append(f"{e} -> {prev[0]}")
                expiries.append(prev[0])
                continue
        expiries.append(e)
    expiries = sorted(set(expiries))
    nd = _nifty_daily(store, nkey, rcfg.forecast)
    v = rcfg.volatility
    shares = trailing_overnight_shares(nd, lookback=v.overnight_lookback_sessions,
                                       reliable_from=rcfg.forecast.reliable_open_from,
                                       default=v.default_overnight_share)
    vd = pd.read_sql("SELECT session_date, close FROM daily_candles WHERE instrument_key = ? AND complete = 1"
                     " ORDER BY session_date", store.con, params=(vkey,))
    vix_close = sorted((date.fromisoformat(str(x)), float(c)) for x, c in zip(vd["session_date"], vd["close"],
                                                                               strict=True))

    def vix_before(day: date) -> float | None:
        i = bisect.bisect_left(vix_close, (day, -math.inf))
        return vix_close[i - 1][1] if i else None

    def expiry_of(day: date) -> date | None:
        return next((e for e in expiries if e >= day), None)

    def next_expiry_of(day: date) -> date | None:  # R5b: on an expiry day, the following weekly expiry
        return next((e for e in expiries if e > day), None)

    def share(day: date) -> float:
        return shares.get(day, v.default_overnight_share)

    def weights(day: date, expiry: date) -> list[float]:
        return gap_weights(day, expiry, cal.is_trading_day, weekend_gap_weight(v.weekend_variance_multiple,
                                                                                share(day)))

    orb = cfg.strategies.strategies["orb_options"]
    mk = Market(expiry_of=expiry_of, gap_weights=weights, overnight_share=share, r=v.risk_free_rate,
                q=v.dividend_yield, strike_step=orb.strike_selection.strike_step)
    sessions = {dd: make_session(dd, day_bars[dd], vix_bars.get(dd), vix_before(dd)) for dd in used}
    return _S10History(sessions, mk, replace(mk, expiry_of=next_expiry_of), skipped, corrections, stray)


def _s10_history_candidates(cfg: BotConfig, rcfg: ResearchConfig, h: _S10History, days: Sequence[date], *,
                            limits: S10Limits, breakeven: bool = False, expiry: str = "CURRENT"
                            ) -> list[S10Candidate]:
    """ORB candidates on history. ``expiry``: CURRENT (0DTE on expiry day), SKIP (R5a) or NEXT (R5b)."""
    tick = rcfg.shadow.option_tick_size
    fills = orb_study_fills(cfg, tick, S10.LOT_SIZE)
    rules = shadow_rules(cfg, tick)["orb_options"]
    orb_rule = sample_settings(cfg, rcfg).orb
    cost_fn = ChargeCalculator(cfg.settings.costs).round_trip
    trigger = S10.BREAKEVEN_TRIGGER if breakeven else None
    out: list[S10Candidate] = []
    for day in days:
        s = h.sessions[day]
        is_expiry = h.mk.expiry_of(day) == day
        for e in our_entries(s, orb_rule, IST):
            at = datetime.combine(day, bar_close(e.m))
            key = f"ORB|{day.isoformat()}|{e.m}|{e.direction}"
            refusal: str | None = None
            if is_expiry and expiry == "SKIP":
                refusal = "R5A_EXPIRY_DAY"
            elif e.m >= SQUARE_OFF_BAR:
                refusal = "AFTER_SQUARE_OFF"
            p = Pricer(s, e.m, h.mk_next if is_expiry and expiry == "NEXT" else h.mk)
            prep: S10Prepared | None = None
            if refusal is None:
                got = s10_prepare(e, p, fills, rules) if p.ok else "NO_PRICER"
                if isinstance(got, str):
                    refusal = got
                else:
                    prep = got

            def size(budget: float, prep: S10Prepared | None = prep) -> tuple[int, float]:
                assert prep is not None
                return s10_size(entry=prep.ask0, stop=prep.lv.stop, lot=S10.LOT_SIZE, budget=budget,
                                capital=limits.capital, exit_slip=fills.slippage, cost_fn=cost_fn,
                                margin_buffer=limits.margin_buffer)

            def outcome(qty: int, s: Session = s, e: Entry = e, p: Pricer = p, prep: S10Prepared | None = prep
                        ) -> S10Outcome:
                assert prep is not None
                t, armed = s10_walk(s, e, p, fills, rules, prep, qty, be_trigger=trigger)
                return S10Outcome(datetime.combine(e.day, bar_close(t.exit_m)), float(t.net), t.exit_reason,
                                  ("breakeven_armed",) if armed else ())

            out.append(S10Candidate(key, "orb_options", day, at, size, outcome, refusal,
                                    {"expiry_day": is_expiry}))
    return out


def _s10_shadow_candidates(cfg: BotConfig, rcfg: ResearchConfig, store: ResearchStore, *, limits: S10Limits,
                           breakeven: bool = False, expiry: str = "CURRENT",
                           r5b_log: dict[str, Any] | None = None) -> list[S10Candidate]:
    """The FILLED d2.1 shadow trades (ORB and VWAP + EMA) as candidates, re-sized with the bot's sizer."""
    sc, nkey = rcfg.shadow, rcfg.instruments.nifty_index_key
    rules = shadow_rules(cfg, sc.option_tick_size)
    cost_fn = ChargeCalculator(cfg.settings.costs).round_trip
    quotes = _quote_reader(store)
    contracts = _option_contracts(store, nkey) if expiry == "NEXT" else []
    trigger = S10.BREAKEVEN_TRIGGER if breakeven else None
    out: list[S10Candidate] = []
    for row in store.shadow_rows(S10.SHADOW_SIM_VERSION):
        if row["status"] != "FILLED" or row["net"] is None:
            continue
        sid = str(row["strategy_id"])
        r = rules[sid]
        gen = datetime.fromisoformat(str(row["generated_at"]))
        day = gen.date()
        close_at = datetime.combine(day, SHADOW_SESSION_CLOSE, tzinfo=gen.tzinfo)
        key = f"{sid}|{row['signal_id']}"
        is_0dte = date.fromisoformat(str(row["expiry"])) == day
        refusal: str | None = None
        t = {k: row[k] for k in ("entry_ref", "stop", "target", "entry_price", "exit_price", "instrument_key")}
        t["entry_time"] = datetime.fromisoformat(str(row["entry_time"]))
        t["exit_time"] = datetime.fromisoformat(str(row["exit_time"]))
        t["exit_reason"] = str(row["exit_reason"])
        if is_0dte and expiry == "SKIP":
            refusal = "R5A_EXPIRY_DAY"
        elif is_0dte and expiry == "NEXT":
            c = select_contract(float(row["spot"]), str(row["option_type"]), day + timedelta(days=1), contracts,
                                mode=r.strike_mode, offset=r.strike_offset, step=r.strike_step)
            log = r5b_log if r5b_log is not None else {}
            log["expiry_day_trades"] = log.get("expiry_day_trades", 0) + 1
            if c is None:
                refusal = "R5B_NOT_AVAILABLE_NO_CONTRACT"
            else:
                start = gen - timedelta(seconds=r.max_quote_age_seconds + 1)
                sim = shadow_simulate(gen, quotes(c.instrument_key, start, close_at), r, lot_size=c.lot_size,
                                      cost_fn=cost_fn)
                if sim.status != "FILLED":
                    refusal = f"R5B_NOT_AVAILABLE_{sim.status}"
                else:
                    t = {"entry_ref": sim.entry_ref, "stop": sim.stop, "target": sim.target,
                         "entry_price": sim.entry_price, "exit_price": sim.exit_price,
                         "instrument_key": c.instrument_key, "entry_time": sim.entry_time,
                         "exit_time": sim.exit_time, "exit_reason": str(sim.exit_reason)}
            if refusal is None:
                log["available"] = log.get("available", 0) + 1
            else:
                log.setdefault("not_available", {})[refusal] = log.get("not_available", {}).get(refusal, 0) + 1

        def size(budget: float, t: dict[str, Any] = t, r: TradeRules = r) -> tuple[int, float]:
            return s10_size(entry=float(t["entry_ref"]), stop=float(t["stop"]), lot=S10.LOT_SIZE, budget=budget,
                            capital=limits.capital, exit_slip=r.slippage_ticks * r.tick_size, cost_fn=cost_fn,
                            margin_buffer=limits.margin_buffer)

        def outcome(qty: int, t: dict[str, Any] = t, r: TradeRules = r, close_at: datetime = close_at) -> S10Outcome:
            entry, exit_ = float(t["entry_price"]), float(t["exit_price"])
            exit_at, reason = t["exit_time"], t["exit_reason"]
            flags: tuple[str, ...] = ()
            if trigger is not None:
                ref0, stop0 = float(t["entry_ref"]), float(t["stop"])
                lv = Levels(ref0, stop0, None if t["target"] is None else float(t["target"]), ref0 - stop0)
                qe = s10_resim(quotes(str(t["instrument_key"]), t["entry_time"], close_at), t["entry_time"], entry, lv,
                               r, qty, cost_fn, be_trigger=trigger)
                if qe is not None and qe.armed:
                    flags = ("breakeven_armed",)
                if qe is not None and qe.reason == S10_BREAKEVEN_STOP and qe.exit_time < exit_at:
                    exit_at, exit_, reason = qe.exit_time, qe.exit_price, qe.reason
            net = (exit_ - entry) * qty - cost_fn(qty, entry, exit_)
            return S10Outcome(exit_at, round(net, 2), reason, flags)

        out.append(S10Candidate(key, sid, day, t["entry_time"], size, outcome, refusal, {"zero_dte": is_0dte}))
    return out


def _s10(args: argparse.Namespace, cfg: BotConfig, rcfg: ResearchConfig, store: ResearchStore) -> int:
    """Study S10 (docs/research/S10-prereg.md, s10.v1): R1, R3, R5a, R5b on 2022-2025 history (ORB); R2 on the
    shadow outcomes (ORB + VWAP + EMA); R4 skipped (no BANKNIFTY data)."""
    h = _s10_history(cfg, rcfg, store)
    if h is None:
        print("no NIFTY 1-minute history yet: run `python -m research history` first")
        return 1
    limits = s10_limits(cfg)
    verdict_days = [d for d in sorted(h.sessions) if S10.VERDICT_FROM <= d <= S10.VERDICT_TO]
    after_days = [d for d in sorted(h.sessions) if d >= S10.AFTER_S9_FROM]
    base_p = S10Policy(S10.BASE)
    policies = {
        S10.R2: S10Policy(S10.R2, bot_max_entries=S10.R2_MAX_ENTRIES, bot_losses_in_a_row=S10.R2_LOSSES_IN_A_ROW),
        S10.R2_CROSS_DAY: S10Policy(S10.R2_CROSS_DAY, bot_max_entries=S10.R2_MAX_ENTRIES,
                                    bot_losses_in_a_row=S10.R2_LOSSES_IN_A_ROW, streak_across_days=True),
        S10.R3: S10Policy(S10.R3, half_after_first_win=True, half_share=S10.R3_BUDGET_SHARE),
        S10.R3_EXACT_HALF: S10Policy(S10.R3_EXACT_HALF, half_after_first_win=True, half_share=S10.R3_BUDGET_SHARE,
                                     half_exact=True),
    }

    def history_runs(days: Sequence[date], names: Sequence[str]) -> dict[str, S10RunResult]:
        def cands(**kw: Any) -> list[S10Candidate]:
            return _s10_history_candidates(cfg, rcfg, h, days, limits=limits, **kw)
        base = cands()
        out = {S10.BASE: s10_run(base, base_p, limits)}
        for n in names:
            if n == S10.R1:
                out[n] = s10_run(cands(breakeven=True), replace(base_p, name=n), limits)
            elif n == S10.R5A:
                out[n] = s10_run(cands(expiry="SKIP"), replace(base_p, name=n), limits)
            elif n == S10.R5B:
                out[n] = s10_run(cands(expiry="NEXT"), replace(base_p, name=n), limits)
            else:
                out[n] = s10_run(base, policies[n], limits)
        return out

    hist = history_runs(verdict_days, [S10.R1, S10.R2, S10.R3, S10.R3_EXACT_HALF, S10.R5A, S10.R5B])
    after = history_runs(after_days, [S10.R1, S10.R3, S10.R5A, S10.R5B]) if after_days else {}
    r5b_log: dict[str, Any] = {}
    sh_base = _s10_shadow_candidates(cfg, rcfg, store, limits=limits)
    shadow = {S10.BASE: s10_run(sh_base, base_p, limits)}
    for n in (S10.R2, S10.R2_CROSS_DAY, S10.R3, S10.R3_EXACT_HALF):
        shadow[n] = s10_run(sh_base, policies[n], limits)
    shadow[S10.R1] = s10_run(_s10_shadow_candidates(cfg, rcfg, store, limits=limits, breakeven=True),
                             replace(base_p, name=S10.R1), limits)
    shadow[S10.R5A] = s10_run(_s10_shadow_candidates(cfg, rcfg, store, limits=limits, expiry="SKIP"),
                              replace(base_p, name=S10.R5A), limits)
    shadow[S10.R5B] = s10_run(_s10_shadow_candidates(cfg, rcfg, store, limits=limits, expiry="NEXT", r5b_log=r5b_log),
                              replace(base_p, name=S10.R5B), limits)
    bank = {t: store.con.execute(f"SELECT COUNT(*) FROM {t} WHERE instrument_key LIKE '%Bank%'"  # noqa: S608
                                 " OR instrument_key LIKE '%BANK%'").fetchone()[0]
            for t in ("minute_candles", "daily_candles")}
    bank["contracts_underlying"] = store.con.execute("SELECT COUNT(*) FROM contracts WHERE underlying_key LIKE"
                                                     " '%Bank%' OR underlying_key LIKE '%BANK%'").fetchone()[0]
    days_sh = sorted({c.day for c in sh_base})
    data = {
        "history_verdict": {"from": verdict_days[0].isoformat() if verdict_days else None,
                            "to": verdict_days[-1].isoformat() if verdict_days else None,
                            "sessions": len(verdict_days)},
        "history_after_s9": {"sessions": len(after_days), "days": [d.isoformat() for d in after_days]},
        "s9_test_period_not_used": f"{S10.S9_TEST_FROM} .. {S10.S9_TEST_TO} (1-minute history never loaded)",
        "skipped_sessions": h.skipped,
        "expiry_corrections": h.corrections,
        "stray_bars_ignored": {"sessions": len(h.stray_bars), "bars": sum(h.stray_bars.values()),
                               "first": min(h.stray_bars, default=None), "last": max(h.stray_bars, default=None)},
        "shadow": {"candidates": len(sh_base), "first_day": days_sh[0].isoformat() if days_sh else None,
                   "last_day": days_sh[-1].isoformat() if days_sh else None, "sessions": len(days_sh),
                   "by_strategy": dict(Counter(c.strategy for c in sh_base)), "sim_version": S10.SHADOW_SIM_VERSION,
                   "r5b": r5b_log},
        "banknifty_rows": bank,
        "limits": vars(limits),
        "lot_size": S10.LOT_SIZE,
    }
    rep = s10_build(history=hist, after_s9=after, shadow=shadow, data=data)
    body = json.dumps(rep, indent=1, default=str)
    store.save_report("s10_rule_changes", body)
    print(body if args.json else s10_render(rep))
    return 0


def _fixed_expiry(expiry: date) -> Callable[[date], date | None]:
    """``Market.expiry_of`` for one contract: always its own expiry."""
    def of(_day: date) -> date | None:
        return expiry
    return of


def _pricer_check(args: argparse.Namespace, cfg: BotConfig, rcfg: ResearchConfig, store: ResearchStore) -> int:
    """Study T1 (design STUDY_T1 t1.v1): the E1 pricer, composed as in ``orb-study``, vs archived option mids."""
    nkey, vkey = rcfg.instruments.nifty_index_key, rcfg.instruments.india_vix_key
    sessions = store.daily_sessions(nkey)
    if not sessions:
        print("no NIFTY daily history yet: run `python -m research history` first")
        return 1
    cal = SessionCalendar.from_sessions(sessions, configured_holidays=cfg.settings.market_session.holidays)
    v = rcfg.volatility
    shares = trailing_overnight_shares(_nifty_daily(store, nkey, rcfg.forecast),
                                       lookback=v.overnight_lookback_sessions,
                                       reliable_from=rcfg.forecast.reliable_open_from,
                                       default=v.default_overnight_share)

    def share(day: date) -> float:
        return shares.get(day, v.default_overnight_share)

    def weights(day: date, expiry: date) -> list[float]:
        return gap_weights(day, expiry, cal.is_trading_day, weekend_gap_weight(v.weekend_variance_multiple,
                                                                                share(day)))

    strike_step = cfg.strategies.strategies["orb_options"].strike_selection.strike_step
    contracts = _option_contracts(store, nkey)
    days = sorted(d for d in store.archived_days("OPT") if T1_FIRST <= d <= T1_LAST)
    skipped: dict[str, int] = {}

    def skip(why: str) -> None:
        skipped[why] = skipped.get(why, 0) + 1

    samples: list[PricerSample] = []
    for day in days:
        first = store.last_archived_quote(nkey, _ms(datetime.combine(day, time(15, 30), tzinfo=IST)), kind="MKT",
                                          max_age_ms=8 * 3600 * 1000)
        if first is None:
            skip("session without archived NIFTY quotes")
            continue
        ref = float(first["ltp"])
        lo_ms = _ms(datetime.combine(day, time(9, 0), tzinfo=IST))
        hi_ms = _ms(datetime.combine(day, time(15, 35), tzinfo=IST))
        recorded: dict[str, tuple[Contract, list[int], list[Any]]] = {}
        for c in contracts:
            if day <= c.expiry <= day + timedelta(days=21) and abs(c.strike - ref) <= 1500:
                rows = store.archived_quotes(c.instrument_key, lo_ms, hi_ms)
                if rows:
                    recorded[c.instrument_key] = (c, [int(r["received_ms"]) for r in rows], rows)
        for cp in T1_CHECKPOINTS:
            ms = _ms(datetime.combine(day, cp, tzinfo=IST))
            sq = store.last_archived_quote(nkey, ms, kind="MKT", max_age_ms=T1_SPOT_AGE * 1000)
            vq = store.last_archived_quote(vkey, ms, kind="MKT", max_age_ms=T1_VIX_AGE * 1000)
            if sq is None or vq is None or not vq["ltp"]:
                skip("checkpoint without a fresh NIFTY / VIX quote")
                continue
            spot, vix = float(sq["ltp"]), float(vq["ltp"])
            m0 = bar_index(cp) - 1
            at_cp: list[tuple[Contract, Any]] = []
            for c, times, rows in recorded.values():
                i = bisect.bisect_right(times, ms) - 1
                if i >= 0 and times[i] >= ms - T1_OPTION_AGE * 1000:
                    at_cp.append((c, rows[i]))
            atm = {(e, t): atm_strike([c.strike for c, _ in at_cp if c.expiry == e and c.option_type == t], spot)
                   for e in {c.expiry for c, _ in at_cp} for t in ("CE", "PE")}
            pricers: dict[date, Pricer] = {}
            for c, row in at_cp:
                bid, ask = row["bid"], row["ask"]
                if not quote_ok(bid, ask):
                    skip("option quote filter")
                    continue
                if c.expiry not in pricers:
                    mk = Market(expiry_of=_fixed_expiry(c.expiry), gap_weights=weights, overnight_share=share,
                                r=v.risk_free_rate, q=v.dividend_yield, strike_step=strike_step)
                    pricers[c.expiry] = Pricer(make_session(day, {}, {bar_start(m0): vix}), m0, mk)
                p = pricers[c.expiry]
                call = c.option_type == "CE"
                model = p.value(m0, spot, c.strike, call) if p.ok else 0.0
                if not p.ok or model <= 0:
                    skip("no model price")
                    continue
                delta = float(row["delta"]) if row["delta"] is not None else None
                samples.append(PricerSample(day, cp, c.expiry, p.dte, c.strike, call, spot, vix, float(bid),
                                            float(ask), delta, model, p.v0, p.years0, v.risk_free_rate,
                                            v.dividend_yield,
                                            t1_moneyness(call, c.strike, atm[(c.expiry, c.option_type)], delta)))
    if not samples:
        print("no samples: run `python -m research archive-quotes` first")
        return 1
    rep = run_pricer_check(samples, data={"sessions_considered": [d.isoformat() for d in days], "skipped": skipped})
    body = json.dumps(rep, indent=1, default=str)
    store.save_report("t1_pricer_check", body)
    print(body if args.json else "\n".join(render_pricer_check(rep)))
    return 0


def _tbs_ms(day: date, t: time) -> int:
    return _ms(datetime.combine(day, t, tzinfo=IST))


def _tbs_shadow(args: argparse.Namespace, cfg: BotConfig, rcfg: ResearchConfig, store: ResearchStore) -> int:
    """TBS shadow S1 / S2 on archived quotes of the nearest expiry: tbs.v4 (1 lot, rupees and R, six variants incl.
    S1c with 0.15-delta wings; report tbs_shadow_v4), tbs.v3 with --v3 (report tbs_shadow_v3), tbs.v2 with --v2
    (report tbs_shadow_v2) or tbs.v1 with --v1 (report tbs_shadow). Never an order."""
    nkey = rcfg.instruments.nifty_index_key
    sessions = store.daily_sessions(nkey)
    if not sessions:
        print("no NIFTY daily history yet: run `python -m research history` first")
        return 1
    cal = SessionCalendar.from_sessions(sessions, configured_holidays=cfg.settings.market_session.holidays)
    step = cfg.strategies.strategies["orb_options"].strike_selection.strike_step
    if step != TBS_STRIKE_STEP:
        print(f"configured strike step {step} differs from the registered {TBS_STRIKE_STEP}")
        return 1
    contracts = _option_contracts(store, nkey)
    days = sorted(d for d in store.archived_days("OPT") if d >= TBS_FIRST)
    chains: list[TbsChain] = []
    skipped: dict[str, int] = {}
    lots = {c.lot_size for c in contracts}
    for day in days:
        lo_ms, hi_ms = _tbs_ms(day, time(9, 0)), _tbs_ms(day, time(15, 35))
        last = store.last_archived_quote(nkey, hi_ms, kind="MKT", max_age_ms=hi_ms - lo_ms)
        if last is None:
            skipped["session without archived NIFTY quotes"] = skipped.get("session without archived NIFTY "
                                                                           "quotes", 0) + 1
            continue
        ref = float(last["ltp"])
        options: dict[tuple[float, bool], TbsSeries] = {}
        expiry: date | None = None
        for c in sorted((c for c in contracts if c.expiry >= day and abs(c.strike - ref) <= 2000),
                        key=lambda c: c.expiry):
            if expiry is not None and c.expiry != expiry:
                break
            rows = store.archived_quotes(c.instrument_key, lo_ms, hi_ms)
            if not rows:
                continue
            expiry = c.expiry
            options[(c.strike, c.option_type == "CE")] = TbsSeries(
                [TbsQ(int(r["received_ms"]), r["bid"], r["ask"], float(r["delta"]) if r["delta"] is not None
                      else None) for r in rows])
        if expiry is None:
            skipped["no archived option quotes"] = skipped.get("no archived option quotes", 0) + 1
            continue
        dte = sum(1 for k in range(1, (expiry - day).days + 1) if cal.is_trading_day(day + timedelta(days=k)))

        def spot(ms: int) -> float | None:
            q = store.last_archived_quote(nkey, ms, kind="MKT", max_age_ms=60_000)
            return float(q["ltp"]) if q is not None and q["ltp"] else None

        chains.append(TbsChain(day, expiry, dte, options, spot, _tbs_ms))
    if not chains or len(lots) != 1:
        print("no archived sessions (run `python -m research archive-quotes`)" if not chains
              else f"more than one lot size in the contract list: {sorted(lots)}")
        return 1
    fills = orb_study_fills(cfg, 0.05, lots.pop())
    data = {"sessions": [c.day.isoformat() for c in chains], "skipped": skipped}
    if args.v1:
        rep = run_tbs(chains, fills, data=data)
        name, lines = "tbs_shadow", render_tbs
    else:
        if args.v2:
            rep = run_tbs_v2(chains, fills, data=data)
            name, lines = "tbs_shadow_v2", render_tbs_v2
        elif args.v3:
            rep = run_tbs_v3(chains, fills, data=data)
            name, lines = "tbs_shadow_v3", render_tbs_v3
        else:
            rep = run_tbs_v4(chains, fills, data=data)
            name, lines = "tbs_shadow_v4", render_tbs_v4
    body = json.dumps(rep, indent=1, default=str)
    store.save_report(name, body)
    print(body if args.json else "\n".join(lines(rep)))
    return 0


def _mc_drawdown(args: argparse.Namespace, store: ResearchStore) -> int:
    """Study T2 (design STUDY_T2 t2.v1): one-year drawdowns of assumed premium-selling shapes. Synthetic only."""
    rep = run_mc(progress=lambda m: print(m, file=sys.stderr, flush=True))
    body = json.dumps(rep, indent=1, default=str)
    store.save_report("t2_montecarlo_drawdown", body)
    print(body if args.json else "\n".join(render_mc(rep)))
    return 0


def _day_gate(args: argparse.Namespace, cfg: BotConfig, rcfg: ResearchConfig, store: ResearchStore) -> int:
    """S7 shadow gate for one stored session, with the filters chosen by the stored s7_day_filter_study report."""
    body = store.latest_report("s7_day_filter_study")
    if body is None:
        print("no s7_day_filter_study report yet: run `python -m research day-filter-study` first")
        return 1
    chosen = json.loads(body).get("chosen", {})
    filters = []
    for strategy, name in chosen.items():
        if name:  # "SKIP <strategy> when <cond> = <bucket>"
            cond, bucket = name.split(" when ", 1)[1].split(" = ")
            filters.append(FilterSpec(strategy, cond, bucket))
    inp = _s7_inputs(cfg, rcfg, store)
    if inp is None or args.day not in inp.buckets:
        print(f"{args.day} is not a full session in the research store")
        return 1
    b = inp.buckets[args.day]
    print("\n".join(render_gate(args.day, decide_gate(args.day, b, filters), b)))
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


def recorded_bands(cfg: BotConfig, history: Sequence[RecordingPeriod] = (),
                   day: date | None = None) -> RecordingPeriod:
    """The option bands recorded on ``day``: the first ``history`` period that covers it, else
    the bot's current configuration (``until`` is then ``date.max``)."""
    if day is not None:
        for p in history:
            if day <= p.until:
                return p
    rec = cfg.settings.market_recording
    return RecordingPeriod(until=date.max, strike_band=cfg.settings.instruments.strike_band,
                           next_expiry_band=rec.next_expiry_band if rec.enabled else 0,
                           near_expiry_wing_band=rec.near_expiry_wing_band if rec.enabled else 0)


def expected_option_contracts(cfg: BotConfig, history: Sequence[RecordingPeriod] = (),
                              day: date | None = None) -> int:
    """Option contracts the bot kept subscribed (on ``day``, see ``recorded_bands``): nearest
    expiry ATM +/- strike_band and, when recorded, the next expiry ATM +/- next_expiry_band
    (CE and PE each). Recording-only wings widen the nearest expiry to ATM +/- near_expiry_wing_band."""
    b = recorded_bands(cfg, history, day)
    n = 2 * (2 * max(b.strike_band, b.near_expiry_wing_band) + 1)
    if b.next_expiry_band > 0:
        n += 2 * (2 * b.next_expiry_band + 1)
    return n


def core_band_for(b: RecordingPeriod, q: DataQualitySection) -> CoreBand | None:
    """The core band of a day recorded with bands ``b``; None when nothing wider was recorded
    (every row is then core, exactly as before the wider recording)."""
    next_core = min(b.next_expiry_band, q.core_next_expiry_band)
    if b.near_expiry_wing_band <= b.strike_band and b.next_expiry_band <= next_core:
        return None
    return CoreBand(near_band=b.strike_band, next_band=next_core, strike_step=float(q.strike_step))


def nifty_expiry_days(cfg: BotConfig, rcfg: ResearchConfig, store: ResearchStore, start: date, end: date) -> set[date]:
    """NIFTY weekly expiry days (dte 0) in [start, end], from data already stored: research's
    weekly-expiry rules on the session calendar (a holiday moves an expiry to the trading day
    before), plus every expiry of the stored NIFTY option contracts. No Upstox call."""
    nkey = rcfg.instruments.nifty_index_key
    observed = store.observed_expiries(nkey)
    cal = SessionCalendar.from_sessions(store.daily_sessions(nkey),
                                        configured_holidays=cfg.settings.market_session.holidays)
    ruled = {e.expiry for e in weekly_expiries(start, end, rcfg.weekly_expiry_rules, cal, observed=observed)}
    return ruled | {d for d in observed if start <= d <= end}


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
    contracts = {c.instrument_key: (c.strike, c.expiry) for c in _option_contracts(store, index_key)}
    expiry_days = nifty_expiry_days(cfg, rcfg, store, days[0], days[-1])
    reports = []
    for d in days:
        market = raw_quotes(trading, d, "market_quotes")
        futures = {str(r["instrument_key"]) for r in market} - {index_key, vix_key}
        bands = recorded_bands(cfg, q.recording_history, d)
        rep = day_quality(d, raw_quotes(trading, d, "option_quotes"), market, recorded_signals(trading, d),
                          index_key=index_key, futures_keys=futures, vix_key=vix_key,
                          expected_option_contracts=args.expected_contracts or expected_option_contracts(
                              cfg, q.recording_history, d),
                          th=th, core_band=core_band_for(bands, q), contracts=contracts,
                          expiry_day=d in expiry_days)
        reports.append(rep)
        if not args.json:
            print("\n".join(render_text(rep)))
    streak = consecutive_clean(reports)
    summary = {"days": reports, "consecutive_clean": streak, "required": q.clean_sessions_required,
               "expected_option_contracts": expected,
               "expiry_days_not_counted": [r["day"] for r in reports if not r["counted"]]}
    body = json.dumps(summary, indent=1, default=str)
    store.save_report("data_quality", body)
    if args.json:
        print(body)
    else:
        print(f"clean sessions in a row (most recent first): {streak} of {q.clean_sessions_required} required"
              " (expiry days are checked but not counted)")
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
    if cmd == "day-filter-study":
        return _day_filter_study(args, cfg, rcfg, store)
    if cmd == "breakout-strength-study":
        return _breakout_strength_study(args, cfg, rcfg, store)
    if cmd == "s9":
        return _s9(args, cfg, rcfg, store)
    if cmd == "s10":
        return _s10(args, cfg, rcfg, store)
    if cmd == "mc-drawdown":
        return _mc_drawdown(args, store)
    if cmd == "pricer-check":
        return _pricer_check(args, cfg, rcfg, store)
    if cmd == "tbs-shadow":
        return _tbs_shadow(args, cfg, rcfg, store)
    if cmd == "day-gate":
        return _day_gate(args, cfg, rcfg, store)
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
