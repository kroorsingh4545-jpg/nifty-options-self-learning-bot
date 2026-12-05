"""Pre-registered design of study T1: is the research option pricer biased against real quotes? (research only)

Fixed on 2026-12-05, BEFORE the pricer was compared with any recorded quote.
Already seen: D3 (docs/research-r2-findings.md, decision-d3 audit) found India
VIX about 1.7x too high against REALISED intraday NIFTY variance; E1 and S1
(docs/orb-e1-findings.md, docs/s1-vwap-findings.md) list the pricer's known
weaknesses (flat VIX as IV, no skew, no expiry-day IV dynamics). The Phase-1
TBS audit (5 Dec) looked only at the lowest recorded Upstox |delta| per day.
NOT seen: any model price next to any recorded option price.

The fingerprint of ``STUDY_T1`` is recorded in
``docs/t1-pricer-check-preregistration.md`` and checked by
``tests/unit/test_pricer_check_registered.py``. A change needs a new version.
Nothing here can trade: the study reads stored quotes and writes a report.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, time
from typing import Any

STUDY_VERSION = "t1.v1"
REGISTERED_ON = date(2026, 12, 5)
FIRST_SESSION = date(2026, 11, 12)
LAST_SESSION = date(2026, 12, 4)
#: chronological split for the candidate IV-scale correction
FIT_LAST_SESSION = date(2026, 11, 24)
SEED = 20261207
DRAWS = 10_000
#: checkpoint times (IST): the pricer is evaluated at the close of the bar ending here
CHECKPOINTS = (time(9, 20), time(9, 30), time(10, 0), time(11, 0), time(12, 0), time(12, 30), time(13, 30),
               time(14, 0), time(14, 30), time(15, 0))
#: |log(model / mid)| inside this band is "no material bias"
BAND = 0.10
MIN_SESSIONS = 5
MIN_SAMPLES = 30
MIN_MID = 1.0
MAX_SPREAD_SHARE = 0.20  # (ask - bid) / mid
OPTION_QUOTE_MAX_AGE_S = 10
SPOT_MAX_AGE_S = 60
VIX_MAX_AGE_S = 120
#: moneyness buckets by the recorded Upstox |delta| (ATM is by strike, not delta)
MONEYNESS = ("ATM", "CALL_20_30", "PUT_20_30", "CALL_10_20", "PUT_10_20")
DTE_BUCKETS = ("0", "1", "2", "3", "4+")
#: the buckets that decide the verdict for 0-1 DTE premium-selling studies (S1 / S2 hedged)
KEY_DTE = ("0", "1")

STUDY_T1: dict[str, Any] = {
    "version": STUDY_VERSION,
    "scope": "research only; stored data only (quote_archive in data/research.db, after `archive-quotes`); no "
             "Upstox call; never changes the PAPER bot, a strategy, a risk limit, a configuration value or an "
             "existing test; LIVE is never enabled",
    "question": "does research.orb_study.options.Pricer (Black-Scholes, India VIX as a flat IV, D3 business-time "
                "clock), as composed for E1/S1/S7/S8, price NIFTY weekly options like the recorded market mid, by "
                "days to expiry and moneyness?",
    "already_seen": "D3: VIX about 1.7x too high vs realised intraday variance; the pricer's documented weaknesses; "
                    "the lowest recorded Upstox |delta| per day (Phase-1 audit); never a model price next to a "
                    "recorded price",
    "sessions": f"every session from {FIRST_SESSION} to {LAST_SESSION} with archived option quotes",
    "samples": {
        "checkpoints": [t.strftime("%H:%M") for t in CHECKPOINTS],
        "spot": f"the last archived NIFTY index quote at or before the checkpoint, at most {SPOT_MAX_AGE_S} s old",
        "vix": f"the last archived India VIX quote at or before the checkpoint, at most {VIX_MAX_AGE_S} s old",
        "option": f"every recorded NIFTY option contract (current and next weekly expiry) with an archived quote at "
                  f"or before the checkpoint, at most {OPTION_QUOTE_MAX_AGE_S} s old, bid > 0, ask >= bid, "
                  f"mid = (bid + ask) / 2 >= {MIN_MID}, (ask - bid) / mid <= {MAX_SPREAD_SHARE}",
        "contract": "strike / expiry / type from the stored contract list (research `contracts`)",
    },
    "model": "Pricer(session with VIX at the checkpoint bar, bar m0 closing at the checkpoint, Market(expiry_of = "
             "the contract's own expiry, gap_weights / overnight_share / weekend weight exactly as the orb-study "
             "composition root, r 0.065, q 0, strike step 50)).value(m0, spot, strike, call)",
    "buckets": {
        "dte": "trading sessions after the day up to the expiry (Pricer.dte): 0, 1, 2, 3, 4+",
        "moneyness": "ATM = per option type the strike nearest the spot (tie: the lower strike); CALL_20_30 / "
                     "PUT_20_30 = recorded Upstox |delta| in [0.20, 0.30); CALL_10_20 / PUT_10_20 = [0.10, 0.20); "
                     "every other quote is used only in the overall descriptive rows; quotes without a recorded "
                     "delta never enter a wing bucket (counted)",
    },
    "metric": "bias = median over the bucket's samples of log(model / mid); also the median rupee error per lot "
              "((model - mid) x 65) and the median IV scale k = sqrt(implied total variance of the mid / the "
              "pricer's total variance), i.e. the factor on VIX that would reproduce the mid",
    "interval": f"day-block bootstrap (whole sessions with replacement), {DRAWS:,} draws, seed {SEED}, 95 % "
                f"percentile interval of the bucket median",
    "bucket_verdict": {
        "INSUFFICIENT": f"fewer than {MIN_SESSIONS} sessions or fewer than {MIN_SAMPLES} samples (numbers still "
                        f"shown)",
        "OK": f"the 95 % interval lies inside [-{BAND}, +{BAND}]",
        "MATERIAL": f"the 95 % interval lies entirely above +{BAND} or entirely below -{BAND}",
        "UNCLEAR": "otherwise",
    },
    "overall_verdict": {
        "key_buckets": "DTE 0 and 1 x the five moneyness buckets (10 buckets): the ones S1 (09:20 hedged "
                       "straddle / iron butterfly) and S2 (13:30 far-OTM credit spread) would use",
        "RELIABLE_0_1_DTE": "every key bucket OK",
        "UNRELIABLE_0_1_DTE": "any key bucket MATERIAL",
        "UNDETERMINED": "otherwise (including INSUFFICIENT); re-run as recorded sessions accumulate, the design "
                        "stays t1.v1",
    },
    "correction": {
        "what": "candidate IV scale k per (moneyness, DTE 0 / 1 / 2+), the median k on the FIT sessions",
        "split": f"fit: sessions up to {FIT_LAST_SESSION}; test: later sessions, touched once",
        "holds": f"on the test sessions the corrected bias's 95 % interval lies inside [-{BAND}, +{BAND}] "
                 f"(sessions and samples minimums as above, else INSUFFICIENT)",
        "use": "descriptive only: never applied to an earlier study; using it in a premium-selling history study "
               "needs that study's own pre-registration",
    },
    "descriptive": ["bias by checkpoint time (morning 09:20-10:00 vs afternoon 13:30-15:00) for DTE 0-1",
                    "put-wing minus call-wing bias (skew) by DTE",
                    "all quotes pooled by DTE"],
    "consequence": "UNRELIABLE and the correction does not hold -> 0-1 DTE premium-selling history estimates from "
                   "this pricer are not usable; forward recorded quotes only. UNRELIABLE and it holds -> a later "
                   "study may use the corrected pricer with its own registration. Nothing changes the PAPER bot",
    "limits": ["about three weeks of recorded quotes, all at India VIX 15-18 (no high-volatility day)",
               "only 3-4 expiry days (0 DTE) in the window", "5-second sampled quotes; mid is not a fill price",
               "recorded band ATM +/-5 (current expiry) and +/-3 (next): far wings are rarely recorded",
               "the recorded Upstox delta is the broker's own model (used only to bucket)"],
}


def fingerprint(study: dict[str, Any] = STUDY_T1) -> str:
    """SHA-256 of the canonical JSON of the study design."""
    return hashlib.sha256(json.dumps(study, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


#: the fingerprint recorded in docs/t1-pricer-check-preregistration.md
REGISTERED_FINGERPRINT = "f5bffeb4a0db090539535e53c217345a6fad3e69f5af51a1d22658a93eced079"

__all__ = ["BAND", "CHECKPOINTS", "DRAWS", "DTE_BUCKETS", "FIRST_SESSION", "FIT_LAST_SESSION", "KEY_DTE",
           "LAST_SESSION", "MAX_SPREAD_SHARE", "MIN_MID", "MIN_SAMPLES", "MIN_SESSIONS", "MONEYNESS",
           "OPTION_QUOTE_MAX_AGE_S", "REGISTERED_FINGERPRINT", "REGISTERED_ON", "SEED", "SPOT_MAX_AGE_S",
           "STUDY_T1", "STUDY_VERSION", "VIX_MAX_AGE_S", "fingerprint"]
