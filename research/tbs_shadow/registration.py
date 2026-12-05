"""Pre-registered design of the TBS shadow simulators S1 and S2 (research only, recorded quotes only).

Fixed on 2026-12-05 by owner decision, BEFORE either simulator was run on any recorded session.
Already seen: study T1 (docs/t1-pricer-check-findings.md: the research pricer is far too cheap on expiry
day, too dear 2-3 days out, so these simulators use RECORDED bid / ask only, never a model price); study T2
(docs/t2-montecarlo-findings.md: about Rs 1,000 risk per trade and one trade per strategy per day); the
Phase-1 TBS audit (reference ideas: S1 09:20 short straddle with 20 % per-leg stops, S2 ~13:30 far-OTM
sell with 50-60 % stops; our versions are HEDGED). NOT seen: any S1 / S2 outcome on a recorded session.

The fingerprint of ``STUDY_TBS`` is recorded in ``docs/tbs-shadow-preregistration.md`` and checked by
``tests/unit/test_tbs_shadow_registered.py``. A change needs a new version.
Nothing here can trade: the simulators read stored quotes and write a report. Every number marked
NEEDS BACKTEST is an assumption to be tested, not a result.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, time
from typing import Any

STUDY_VERSION = "tbs.v1"
REGISTERED_ON = date(2026, 12, 5)
FIRST_SESSION = date(2026, 11, 12)

#: rupees: the loss to the stops per trade (stop distance + exit slippage + round-trip charges, as the bot's
#: own risk per trade), and the worst case at expiry per trade (the per-strategy daily loss cap, so a gap
#: through every stop still cannot exceed it)
RISK_PER_TRADE = 1_000.0
MAX_LOSS_PER_TRADE = 5_000.0
MAX_LOTS = 10
TRADES_PER_DAY = 1

EXIT_TIME = time(15, 5)  # before the bot's 15:10 square-off window (reference: 15:15 / 15:25)
MONITOR_SECONDS = 60
OPTION_QUOTE_MAX_AGE_S = 10
STALE_QUOTE_MAX_AGE_S = 300
SPOT_MAX_AGE_S = 60
#: an entry quote must have bid > 0, ask >= bid and a spread of at most max(MIN_SPREAD_LIMIT, share x mid)
ENTRY_SPREAD_SHARE = 0.25
MIN_SPREAD_LIMIT = 1.0
STRIKE_STEP = 50

S1_ENTRY = time(9, 20)
S1_WING_STRIKES = 1  # NEEDS BACKTEST
S1_LEG_STOP = 0.20  # reference
S2_ENTRY = time(13, 30)
S2_WING_STRIKES = 1  # NEEDS BACKTEST
S2_LEG_STOP = 0.50  # reference 50-60 %: the tighter end
S2_DELTA_RANGE = (0.10, 0.20)
S2_DELTA_TARGET = 0.15

MIN_SESSIONS_FOR_EVALUATION = 40

STUDY_TBS: dict[str, Any] = {
    "version": STUDY_VERSION,
    "scope": "research SHADOW only; recorded quotes only (quote_archive in data/research.db, after "
             "`archive-quotes`); no Upstox call; never places, sends or simulates an order in the bot; never "
             "changes the PAPER bot, a strategy, a risk limit or a configuration value; S1 and S2 are not bot "
             "strategies and stay disabled; LIVE is never enabled",
    "question": "what would a hedged S1 (09:20 iron butterfly) and a hedged S2 (13:30 far-OTM credit spreads) "
                "have done on each recorded session, filled at the recorded bid / ask, sized at Rs 1,000 risk "
                "per trade, one trade per strategy per day?",
    "already_seen": "T1 pricer bias (recorded mids vs model), T2 drawdown simulation, the Phase-1 audit "
                    "(lowest recorded |delta| per day); never an S1 / S2 outcome",
    "sessions": f"every session from {FIRST_SESSION} with archived option quotes and a NIFTY index quote; the "
                f"nearest weekly expiry only (the bot's trading expiry); one trade per strategy per session",
    "quotes": {
        "spot": f"last archived NIFTY index quote at or before the time, at most {SPOT_MAX_AGE_S} s old",
        "option": f"last archived quote of the contract at or before the time, at most {OPTION_QUOTE_MAX_AGE_S} s "
                  f"old; mid = (bid + ask) / 2 needs bid > 0 and ask >= bid",
        "entry_filter": f"every leg: spread <= max({MIN_SPREAD_LIMIT}, {ENTRY_SPREAD_SHARE} x mid), else NO_DATA",
        "stale": f"while monitoring, a leg without a fresh quote keeps its last quote up to {STALE_QUOTE_MAX_AGE_S} s "
                 f"old (flagged); older: the last known quote, flagged STALE",
    },
    "fills": "sell at the recorded bid minus slippage (rounded down to the tick, at least one tick), buy at the "
             "recorded ask plus slippage (rounded up); slippage = the PAPER broker's slippage ticks x 0.05; "
             "charges per order from the backtest cost model with the configured rates (as E1); every leg is one "
             "order to open and one to close",
    "S1": {
        "entry": S1_ENTRY.strftime("%H:%M"),
        "structure": f"iron butterfly: sell the ATM call and put (strike nearest the spot, tie the lower), buy "
                     f"the call {S1_WING_STRIKES} strike above and the put {S1_WING_STRIKES} strike below "
                     f"(wing {S1_WING_STRIKES * STRIKE_STEP} points, NEEDS BACKTEST)",
        "leg_stop": f"a side (short leg + its wing) closes at the first monitoring time its short leg's mid is at "
                    f"least {1 + S1_LEG_STOP:.2f} x its entry mid (reference per-leg {S1_LEG_STOP:.0%})",
        "days": "every session (DTE 0-4 of the nearest expiry); the reference trades 0 DTE only, reported as its "
                "own subset",
    },
    "S2": {
        "entry": S2_ENTRY.strftime("%H:%M"),
        "structure": f"two credit spreads opened together as ONE trade (an iron condor): per side sell the OTM "
                     f"strike whose recorded Upstox |delta| is in [{S2_DELTA_RANGE[0]}, {S2_DELTA_RANGE[1]}] and "
                     f"closest to {S2_DELTA_TARGET} (tie: further OTM), buy {S2_WING_STRIKES} strike further OTM "
                     f"(NEEDS BACKTEST); both sides needed, else NO_DATA",
        "leg_stop": f"a side closes at the first monitoring time its short leg's mid is at least "
                    f"{1 + S2_LEG_STOP:.2f} x its entry mid (reference 50-60 %)",
        "days": "every session (DTE 0-4)",
    },
    "both": {
        "monitoring": f"every {MONITOR_SECONDS} s from entry + {MONITOR_SECONDS} s to {EXIT_TIME.strftime('%H:%M')}",
        "position_stop": "everything closes at the first monitoring time the trade's net P&L if closed now "
                         "(all fills, slippage and charges) is at or below minus its planned risk",
        "time_exit": f"{EXIT_TIME.strftime('%H:%M')}: everything still open closes (before the 15:10 square-off)",
        "no_target": "no profit target (the reference has none; NEEDS BACKTEST)",
        "defined_risk": "every short leg is paired with its own long wing (research.multileg.covered); a "
                        "structure that is not covered is never simulated",
    },
    "sizing": {
        "risk_per_lot": "sum over the sides of min(loss if that side's leg stop is hit, the side's vertical max "
                        "loss) per unit x lot + round-trip charges of every order; the stop fill is estimated as "
                        "the stop mid + half the entry spread + slippage and the wing sold at its entry bid "
                        "minus slippage; both sides stopping on one day is counted",
        "max_loss_per_lot": "worst P&L at expiry from the filled entry (research.multileg.max_loss_per_unit) x "
                            "lot + round-trip charges",
        "lots": f"min(floor({RISK_PER_TRADE:.0f} / risk per lot), floor({MAX_LOSS_PER_TRADE:.0f} / max loss per "
                f"lot), {MAX_LOTS}); 0 lots -> NO_TRADE_RISK",
        "unsized": "every session with data also gets a DESCRIPTIVE 1-lot outcome (labelled UNSIZED_1_LOT, never a "
                   "result)",
    },
    "outcomes": ["TRADED", "NO_TRADE_RISK (0 lots at the budget)", "NO_DATA (a leg, the spot or the delta range "
                 "missing at entry)"],
    "report": ["per session and strategy: outcome, DTE, strikes, lots, credit, risk and max loss per lot, which "
               "stops fired and when, sized net P&L, 1-lot net P&L, charges and execution cost",
               "per strategy: sessions, traded, sized total / mean, 1-lot total / mean / median / win share, stop "
               "counts, cost share of gross credit, by DTE (0 DTE separately)"],
    "verdict": f"none: shadow evidence only. An evaluation needs its own pre-registration once a strategy has at "
               f"least {MIN_SESSIONS_FOR_EVALUATION} sessions with data; until then every summary is "
               f"INSUFFICIENT",
    "limits": ["about 16 recorded sessions at first, all at India VIX 15-18, 3 expiry days",
               "the recorded band was ATM +/-5 strikes (nearest) until 5 Dec, so far-OTM S2 strikes and their "
               "wings are often unrecorded (NO_DATA); wider recording from the next session",
               "5-second sampled quotes and 60-second monitoring: a stop fills at the next monitoring time, later "
               "than a live stop; fills at the recorded bid / ask assume the size is available",
               "legs are filled together at one quote time (no legging risk modelled)"],
}


def fingerprint(study: dict[str, Any] = STUDY_TBS) -> str:
    """SHA-256 of the canonical JSON of the study design."""
    return hashlib.sha256(json.dumps(study, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


#: the fingerprint recorded in docs/tbs-shadow-preregistration.md
REGISTERED_FINGERPRINT = "06c9798466c5ba93bdec55a103c095cd8f5d663b4a1b90d53c426ec9ee9aa326"

__all__ = ["ENTRY_SPREAD_SHARE", "EXIT_TIME", "FIRST_SESSION", "MAX_LOSS_PER_TRADE", "MAX_LOTS",
           "MIN_SESSIONS_FOR_EVALUATION", "MIN_SPREAD_LIMIT", "MONITOR_SECONDS", "OPTION_QUOTE_MAX_AGE_S",
           "REGISTERED_FINGERPRINT", "REGISTERED_ON", "RISK_PER_TRADE", "S1_ENTRY", "S1_LEG_STOP",
           "S1_WING_STRIKES", "S2_DELTA_RANGE", "S2_DELTA_TARGET", "S2_ENTRY", "S2_LEG_STOP", "S2_WING_STRIKES",
           "SPOT_MAX_AGE_S", "STALE_QUOTE_MAX_AGE_S", "STRIKE_STEP", "STUDY_TBS", "STUDY_VERSION",
           "TRADES_PER_DAY", "fingerprint"]
