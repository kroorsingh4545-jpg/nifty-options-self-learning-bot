"""Study S1: the research VWAP + EMA rule (research/vwap_study/signals.py) must give
exactly the signals of the bot's strategies/vwap_ema.py on the same candles
(SYNTHETIC random sessions, every signal assumed approved)."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

import numpy as np
import pytest

from config.loader import load_config
from core.clock import IST
from core.models import Candle
from research.__main__ import vwap_rule
from research.vwap_study.signals import Candle5, five_minute_candles, vwap_ema_signals
from strategies.vwap_ema import VwapEmaStrategy

CFG = load_config(use_default_env_file=False)
DAYS = [date(2026, 11, 2) + timedelta(days=i) for i in range(4)]


def sessions(seed: int, *, flat_volume: bool = False) -> list[Candle5]:
    rng = np.random.default_rng(seed)
    price, out = 24500.0, []
    for d in DAYS:
        drift = float(rng.normal(0, 4e-4))
        for k in range(75):
            o = price
            path = o * np.exp(np.cumsum(rng.normal(drift, float(rng.uniform(4e-4, 1.2e-3)), 5)))
            price = float(path[-1])
            st = (datetime.combine(d, time(9, 15)) + timedelta(minutes=5 * k)).time()
            v = 1.0 if flat_volume else float(rng.integers(1_000, 60_000))
            out.append(Candle5(d, st, o, float(max(o, path.max())), float(min(o, path.min())), price, v))
    return out


def bot_signals(cs: list[Candle5], *, min_volume_ratio: float | None = None) -> list[tuple[date, time, str]]:
    st_cfg = CFG.strategies.strategies["vwap_ema"]
    if min_volume_ratio is not None:
        st_cfg = st_cfg.model_copy(update={"params": {**st_cfg.params, "min_volume_ratio": min_volume_ratio}})
    strat = VwapEmaStrategy("vwap_ema", st_cfg, signal_instrument_key="FUT",
                            now_fn=lambda: datetime.combine(DAYS[0], time(9, 14), tzinfo=IST))
    out = []
    for c in cs:
        s = datetime.combine(c.day, c.start, tzinfo=IST)
        candle = Candle(instrument_key="FUT", timeframe_minutes=5, start=s, end=s + timedelta(minutes=5),
                        open=c.o, high=c.h, low=c.lo, close=c.c, volume=int(c.volume))
        for sig in strat.on_candle(candle):
            strat.on_entry_result(sig, True)  # history assumes approval
            out.append((sig.candle_end.date(), sig.candle_end.time(), sig.option_type.value))
    return out


def mine(cs: list[Candle5], *, volume_filter: bool = True) -> list[tuple[date, time, str]]:
    rule = vwap_rule(CFG, volume_filter=volume_filter)
    return [(s.day, s.candle_end, s.option_type) for s in vwap_ema_signals(cs, rule)]


@pytest.mark.parametrize("seed", range(30))
def test_the_research_rule_gives_the_bot_strategys_signals(seed: int) -> None:
    cs = sessions(seed)
    assert mine(cs) == bot_signals(cs)


@pytest.mark.parametrize("seed", range(10))
def test_the_index_proxy_equals_the_bot_without_its_volume_filter(seed: int) -> None:
    cs = sessions(100 + seed, flat_volume=True)
    assert mine(cs, volume_filter=False) == bot_signals(cs, min_volume_ratio=0.0)


def test_synthetic_sessions_do_signal() -> None:
    assert sum(len(mine(sessions(s))) for s in range(10)) >= 10


def test_rule_comes_from_the_bot_configuration() -> None:
    r = vwap_rule(CFG)
    st = CFG.strategies.strategies["vwap_ema"]
    p = st.params
    assert (r.ema_period, r.momentum_bars, r.min_volume_ratio, r.max_vwap_crosses, r.chop_lookback_bars,
            r.max_entries) == (p["ema_period"], p["momentum_bars"], p["min_volume_ratio"], p["max_vwap_crosses"],
                               p["chop_lookback_bars"], p["max_entries_per_direction_per_day"])
    assert (r.window_start, r.window_end, r.timeframe) == (st.entry_window.start, st.entry_window.end,
                                                           st.timeframe_minutes)


def test_five_minute_candles_are_aligned_and_skip_empty_buckets() -> None:
    d = DAYS[0]
    bars = {time(9, 15): (10.0, 11.0, 9.0, 10.5, 5.0), time(9, 19): (10.5, 12.0, 10.0, 11.0, 7.0),
            time(9, 31): (11.0, 11.5, 10.5, 11.2, 1.0)}
    cs = five_minute_candles(d, bars)
    assert [(c.start, c.o, c.h, c.lo, c.c, c.volume) for c in cs] == [
        (time(9, 15), 10.0, 12.0, 9.0, 11.0, 12.0), (time(9, 30), 11.0, 11.5, 10.5, 11.2, 1.0)]
