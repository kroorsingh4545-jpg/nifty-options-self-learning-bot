"""TBS item 5: recording-only wings of the nearest expiry (market_recording.near_expiry_wing_band).

Off by default (the bot subscribes exactly what it did before); when on, the extra strikes are
subscribed and recorded but can never be selected for a trade. SYNTHETIC instrument lists only.
"""

from __future__ import annotations

from typing import Any

from broker.upstox_mapping import parse_instrument
from config.loader import load_config
from config.settings import BotConfig, MarketRecordingSection
from core.enums import OptionType
from research.__main__ import expected_option_contracts
from runtime.contracts import OptionUniverse
from tests.fakes import option_contract
from tests.synthetic import FUT, INDEX, at
from tests.unit.test_bot_integration import Sim, instrument_list

CFG = load_config(use_default_env_file=False)
NEAR, NEXT = "2026-11-10", "2026-11-17"
VIX = CFG.settings.instruments.india_vix_key


def wide_list() -> list[Any]:
    """Both expiries 23800-25200 (cover ATM 24500 +/- 14), and the futures."""
    near = [parse_instrument(option_contract(k, o, NEAR, key=f"NSE_FO|{k}{o}"))
            for k in range(23800, 25250, 50) for o in ("CE", "PE")]
    nxt = [parse_instrument(option_contract(k, o, NEXT, key=f"NSE_FO|N{k}{o}"))
           for k in range(23800, 25250, 50) for o in ("CE", "PE")]
    return near + nxt + [i for i in instrument_list() if i.option_type is None]


#: the recording bands before the owner's 2026-12-05 change (next expiry +/- 3, no wings)
BEFORE = {"next_expiry_band": 3, "near_expiry_wing_band": 0}


def cfg_with(*, strike_band: int | None = None, **rec: Any) -> BotConfig:
    """The configuration with the pre-change recording bands, then ``rec`` on top."""
    s = CFG.settings
    upd: dict[str, Any] = {"market_recording": s.market_recording.model_copy(update={**BEFORE, **rec})}
    if strike_band is not None:
        upd["instruments"] = s.instruments.model_copy(update={"strike_band": strike_band})
    return CFG.model_copy(update={"settings": s.model_copy(update=upd)})


async def prepared(cfg: BotConfig) -> Sim:
    sim = Sim(at(9, 14), cfg=cfg, instruments=wide_list())
    await sim.bot.prepare()
    await sim.step(at(9, 15), 24500.0)
    await sim.bot.recenter_universe()
    return sim


def fed(sim: Sim) -> set[str]:
    return set().union(*(a for a, _ in sim.subs)) - set().union(*(r for _, r in sim.subs))


# --------------------------------------------------------------------------- #
# Off by default: nothing changes
# --------------------------------------------------------------------------- #


def test_the_flag_is_off_by_default_in_code() -> None:
    assert MarketRecordingSection().near_expiry_wing_band == 0
    assert MarketRecordingSection().next_expiry_band == 3


def test_settings_yaml_records_wings_12_and_the_next_expiry_10_and_trades_5() -> None:
    # owner 2026-12-05 (TBS item 5, the Phase-1 audit's suggested values)
    assert CFG.settings.market_recording.near_expiry_wing_band == 12
    assert CFG.settings.market_recording.next_expiry_band == 10
    assert CFG.settings.instruments.strike_band == 5  # the trading band is unchanged


async def test_the_configured_bands_subscribe_95_keys_and_trade_only_atm_5() -> None:
    sim = await prepared(CFG)
    bot = sim.bot
    assert bot.universe is not None and bot.wing_universe is not None and bot.recording_universe is not None
    assert len(bot.universe.subscribed) == 22
    assert len(bot.wing_universe.subscribed) == 50 and len(bot.recording_universe.subscribed) == 42
    assert len(bot.subscribed_keys()) == 50 + 42 + 3 == 95
    assert fed(sim) == bot.subscribed_keys()
    assert expected_option_contracts(CFG) == 50 + 42
    for opt in (OptionType.CE, OptionType.PE):
        for mode in ("ITM", "OTM"):
            for offset in range(13):
                inst = bot.universe.select(24500.0, opt, mode, offset)
                assert (inst is None) == (offset > 5)
                assert inst is None or inst.expiry == bot.universe.expiry


async def test_off_subscribes_exactly_what_the_bot_did_before() -> None:
    cfg = cfg_with()
    sim = await prepared(cfg)
    bot = sim.bot
    assert bot.wing_universe is None
    assert bot.universe is not None and bot.recording_universe is not None
    assert len(bot.universe.subscribed) == 22 and len(bot.recording_universe.subscribed) == 14
    assert fed(sim) == bot.universe.subscribed | bot.recording_universe.subscribed | {INDEX, FUT, VIX}
    assert expected_option_contracts(cfg) == 22 + 14


async def test_a_wing_band_not_wider_than_the_trading_band_adds_nothing() -> None:
    for band in (3, 5):
        sim = await prepared(cfg_with(near_expiry_wing_band=band))
        assert sim.bot.wing_universe is None
        assert len(sim.bot.subscribed_keys()) == 22 + 14 + 3


async def test_recording_disabled_never_adds_wings() -> None:
    sim = await prepared(cfg_with(enabled=False, near_expiry_wing_band=12))
    assert sim.bot.wing_universe is None and sim.bot.recording_universe is None
    assert len(sim.bot.subscribed_keys()) == 22 + 2  # trading band, index, future


# --------------------------------------------------------------------------- #
# On: more is recorded, nothing more can be traded
# --------------------------------------------------------------------------- #


async def test_on_subscribes_the_nearest_expiry_out_to_the_wing_band() -> None:
    cfg = cfg_with(near_expiry_wing_band=12)
    sim = await prepared(cfg)
    bot = sim.bot
    assert bot.universe is not None and bot.wing_universe is not None and bot.recording_universe is not None
    assert bot.wing_universe.expiry == bot.universe.expiry
    assert len(bot.universe.subscribed) == 22  # the trading universe is unchanged
    assert len(bot.wing_universe.subscribed) == 2 * 25
    assert bot.universe.subscribed < bot.wing_universe.subscribed
    assert {"NSE_FO|23900CE", "NSE_FO|25100PE"} <= bot.wing_universe.subscribed
    assert len(bot.subscribed_keys()) == 50 + 14 + 3
    assert fed(sim) == bot.subscribed_keys()
    assert expected_option_contracts(cfg) == 50 + 14


async def test_a_wing_is_never_selected_for_a_trade() -> None:
    sim = await prepared(cfg_with(near_expiry_wing_band=12))
    bot = sim.bot
    assert bot.universe is not None and bot.wing_universe is not None
    band = bot.universe.band
    for opt in (OptionType.CE, OptionType.PE):
        for mode in ("ITM", "OTM"):
            for offset in range(0, 13):
                inst = bot.universe.select(24500.0, opt, mode, offset)
                if offset > band:
                    assert inst is None
                else:
                    assert inst is not None and inst.strike is not None and abs(inst.strike - 24500.0) <= band * 50


async def test_a_narrow_trading_band_refuses_an_offset_beyond_it_even_with_wings_quoted() -> None:
    # strike_band 3 and an OTM 5 rule: before item 5 the contract had no quote (not subscribed);
    # with wings it would have one, so the universe itself must refuse it.
    sim = await prepared(cfg_with(strike_band=3, near_expiry_wing_band=12))
    bot = sim.bot
    assert bot.universe is not None and bot.wing_universe is not None
    assert "NSE_FO|24750CE" in bot.wing_universe.subscribed  # quoted on the feed ...
    assert bot.universe.select(24500.0, OptionType.CE, "OTM", 5) is None  # ... never traded
    assert bot.universe.select(24500.0, OptionType.CE, "OTM", 3) is not None


async def test_the_wings_follow_the_spot_and_shared_keys_stay_on_the_feed() -> None:
    sim = await prepared(cfg_with(near_expiry_wing_band=12))
    bot = sim.bot
    await sim.step(at(9, 16), 24800.0)
    await bot.recenter_universe()
    assert bot.wing_universe is not None and bot.universe is not None
    assert "NSE_FO|25100CE" in bot.wing_universe.subscribed and "NSE_FO|23900CE" not in bot.wing_universe.subscribed
    removed = set().union(*(r for _, r in sim.subs))
    assert not removed & bot.subscribed_keys()
    assert fed(sim) == bot.subscribed_keys()


# --------------------------------------------------------------------------- #
# The universe rule itself
# --------------------------------------------------------------------------- #


def test_select_never_leaves_the_band() -> None:
    contracts = [parse_instrument(option_contract(k, o, NEAR, key=f"NSE_FO|{k}{o}"))
                 for k in range(23800, 25250, 50) for o in ("CE", "PE")]
    u = OptionUniverse(contracts, expiry=contracts[0].expiry, band=2)  # type: ignore[arg-type]
    assert u.select(24500.0, OptionType.PE, "ATM", 0) is not None
    assert u.select(24500.0, OptionType.PE, "OTM", 2) is not None
    assert u.select(24500.0, OptionType.PE, "OTM", 3) is None
    assert u.select(24500.0, OptionType.CE, "ITM", 3) is None
