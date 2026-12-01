"""Pre-registered design of study S1: VWAP + EMA on history (research only).

Fixed on 2026-12-01, BEFORE any result of the study was computed (only the
data inventory of step 1 was looked at: which instruments and date ranges
exist). The fingerprint of ``STUDY_S1`` is recorded in
``docs/s1-vwap-preregistration.md`` and checked by
``tests/unit/test_vwap_study_registered.py``: changing any value fails that
test, so a design change can only happen as a NEW version with its own
registration. Anything found after seeing results is POST-HOC: it is reported
as such and only becomes a hypothesis for forward / shadow testing.

The bot trades VWAP + EMA on NIFTY FUTURES 5-minute candles (VWAP and the
volume filter need traded volume). We hold long 1-minute history only for the
NIFTY INDEX, which has no volume, so the history test runs on a labelled
PROXY; the real futures candles the bot recorded (12 Nov 2026 onward) are used
to measure how far the proxy is from the real rule and to replay the real
PAPER trades.
"""

from __future__ import annotations

import copy
import hashlib
import json
from datetime import date
from typing import Any

STUDY_VERSION = "s1.v2"
V1_REGISTERED_ON = date(2026, 12, 1)
REGISTERED_ON = date(2026, 12, 1)
#: the only independent evidence: sessions on or after this day (forward shadow, needs owner approval)
FORWARD_FROM = date(2026, 12, 2)

STUDY_S1_V1: dict[str, Any] = {
    "version": "s1.v1",
    "scope": "research only; Upstox data already stored; never changes the PAPER bot, a strategy, a risk limit, "
             "a configuration value or an existing test; LIVE is never enabled",
    "data": {
        "history": "NIFTY 50 index, Upstox 1-minute candles (research store), 2022-01-03 onward",
        "iv_input": "India VIX 1-minute close (research store), as in E1",
        "session": {"first_bar": "09:15", "last_bar": "15:29", "min_bars": 370},
        "exclude": "the E1 session rule: first bar not 09:15, last bar not 15:29, or fewer than 370 of 375 "
                   "one-minute bars; every excluded session is listed",
        "candles": "5-minute candles built from the 1-minute bars, aligned to 09:15 (09:15-09:19, 09:20-09:24, "
                   "...); a 5-minute candle with a missing minute is built from the minutes present; a candle "
                   "with no minute is skipped",
        "lot_size": 65,
        "years_tested": [2022, 2023, 2024, 2025],
        "partial_year_reported_separately": 2026,
        "futures_sample": "the NIFTY near-month futures 1- and 5-minute candles the bot recorded in the trading "
                          "database (read-only): November contract 12-23 Nov 2026, December contract from 25 Nov "
                          "2026; no futures history before 12 Nov 2026 exists in our stores",
        "paper_trades": "the bot's PAPER vwap_ema trades and signals in the trading database (read-only), "
                        "9 Nov 2026 onward",
    },
    "proxy": {
        "label": "INDEX PROXY: index price, time-weighted VWAP, no volume filter",
        "vwap": "session average of the typical price (high + low + close) / 3 of the 5-minute index candles, "
                "every candle weighted 1 (the bot's SessionVWAP with volume = 1), reset every day",
        "volume_filter": "NOT applied (the index has no volume); this filter cannot be tested on history",
        "ema": "EMA20 of the index 5-minute closes, carried across days (the bot seeds it from the previous "
               "session); no contract roll, so no reset",
        "everything_else": "exactly the bot's rule (see rules_bot)",
        "proxy_check": "on every session with recorded futures candles: signals of the REAL rule on the futures "
                       "candles (real VWAP, volume filter on) vs the PROXY rule on the index candles of the same "
                       "session; reported: signals each, matched (same direction, candle end within 5 minutes), "
                       "and the share of real signals the proxy finds and of proxy signals the real rule finds; "
                       "with the futures volume filter switched off as a second comparison",
        "cannot_be_tested": ["the volume filter (min_volume_ratio) on history", "futures basis / roll effects",
                             "real option prices (estimated, see option_estimates)",
                             "option liquidity / spread filters of the strike selector"],
    },
    "rules_bot": {
        "source": "strategies/vwap_ema.py and the vwap_ema configuration, read only by the research composition "
                  "root; research/vwap_study/signals.py restates the rule and a parity test drives the real "
                  "strategy on the same candles and requires identical signals",
        "as_of_registration": {"timeframe_minutes": 5, "ema_period": 20, "momentum_bars": 2,
                               "min_volume_ratio": 1.2, "max_vwap_crosses": 4, "chop_lookback_bars": 12,
                               "max_entries_per_direction_per_day": 2, "entry_window": "09:45-14:30 (candle end)",
                               "no_new_entries_after": "14:45 (risk rule; the 14:30 window end binds first)",
                               "strike": "ATM, step 50, premium band 40-400",
                               "stop": "20 % of premium", "target": "2 R",
                               "trailing": "PREMIUM_PERCENT, activation 15 % of entry, step 5 % of the peak",
                               "square_off": "15:10"},
        "signal": "CE when the last 2 closed 5-minute candles both close above VWAP and above EMA20, closes rise "
                  "(each above the one before), EMA slope > 0; PE the mirror image; fires on the transition "
                  "into the condition only (re-arms when it breaks); a setup already true while warming up is "
                  "not a transition; filters: VWAP crosses in the last 12 candles <= 4, volume >= 1.2 x the "
                  "average of the previous 12 candles (futures only); every signal is assumed approved, so each "
                  "direction fires at most 2 times a day",
        "entry": "estimated ATM option premium at the signal candle's end (spot = that candle's close on the "
                 "index); buy at the ask from the cost model",
        "exit_checks": "the E1 rule: every 1-minute bar after entry, the stop on the bar's adverse extreme first, "
                       "then the target on the favourable extreme, then the trailing stop moves (effective from "
                       "the next bar); a stop / target fills at its level, or at the bar's open price if it "
                       "opened through it; square-off at the close of the 15:09 bar",
        "trades_overlap": "every signal is a separate 1-lot trade, also when an earlier trade is still open "
                          "(the bot allows 2 open trades per strategy); the risk gate below is a reported variant",
        "bot_risk_gate_variant": "H1-GATED: the strategy's own risk limits applied in time order per day: at "
                                 "most 2 open trades, at most 4 trades a day, no entry within 15 minutes after a "
                                 "losing exit, stop for the day after 3 consecutive losses or when the day's "
                                 "per-lot result reaches -5,000",
    },
    "option_estimates": {
        "label": "ESTIMATE: Black-Scholes premiums, not real option prices",
        "model": "exactly E1 (research/orb_study/options.py): European BS, r and q from the research config, "
                 "strike step 50, IV = India VIX (flat), nearest weekly expiry (Thursday until 2025-08-28, "
                 "Tuesday from 2025-09-02, holiday -> previous trading day), D3 business-time variance clock",
        "structure": "long ATM call (CE signal) / put (PE signal), 1 lot of 65",
        "costs": "E1 costs: backtest/cost_model.py with the configured charges, half spread 0.25 % of price "
                 "(min 1 tick), buy at ask / sell at bid, plus paper_broker.slippage_ticks, tick 0.05; 2 orders "
                 "per lot (the H6 half exit is 2 lots, each with its own buy and sell)",
        "approximation_check": "the E1 H3 approximation (0.5 x spot points x 65 minus costs) on the H2 hold "
                               "exit is reported next to the Black-Scholes result as a sanity check",
    },
    "r_unit": "R = (entry fill - initial stop level) x 65 rupees per lot; a result in R = net rupees / R",
    "hypotheses": {
        "H1": "VWAP+EMA as the bot runs it (proxy on history). (a) DIRECTION: signed NIFTY move (points, in the "
              "signal's direction) from the signal candle's close to 15, 30 and 60 minutes later (the 1-minute "
              "close at that time, capped at the 15:29 bar; missing -> the latest earlier bar); hit rate and "
              "mean signed move. (b) TRADE: estimated long ATM, our exits, per lot after costs. (c) H1-GATED "
              "variant (reported, pass rule applied)",
        "H2": "same entries, simple exits, paired vs H1: HOLD = 20 % premium stop or 15:10, no target, no "
              "trailing; T1R, T2R, T3R = 20 % stop + fixed target 1, 2, 3 R, no trailing",
        "H3": "H1 trade result by signal time (candle end): before 11:00 / 11:00-12:59 / 13:00 and later",
        "H4": "daily loss count on the H1 trades in time order (by entry, ties by direction CE first): STOP1 = no "
              "new entry after the first losing trade of the day (a loss = net < 0; a trade still open when the "
              "loss closes is kept), STOP2 = after the second; paired per day vs no stop (days with at least "
              "one H1 trade); reported: days cut, and the result of the trades removed",
        "H5": "H1 trade result on weekly-expiry days vs other days (expiries from research.sessions."
              "weekly_expiries, holiday-shifted); pass rule per group and on the difference of means (day-block "
              "bootstrap of each group)",
        "H6": "'smaller losses, bigger wins', same entries, paired vs H1: TIME15 / TIME30 = H1 plus exit at the "
              "close of the bar 15 / 30 minutes after entry if the estimated premium there is not above the "
              "entry fill; HALF = 2 lots, one sold at +1 R (target level), the other keeps the stop raised to "
              "the entry fill, no target, the bot's trailing, square-off 15:10 (result of both lots divided by "
              "2; costs: each lot's own buy and sell order); TRAIL25 = trailing activation 25 %, "
              "step 10 %; TRAIL40 = activation 40 %, step 15 % (both with the 2 R target)",
    },
    "metrics": ["trades", "win rate", "average win (R)", "average loss (R)", "average win / average loss "
                "(target >= 1.5)", "profit factor after costs (target >= 1.3)", "total and mean rupees per lot",
                "max drawdown of the daily cumulative result", "by calendar year",
                "share of total profit from the top 10 % of days", "exit reasons"],
    "pass_rule": {
        "after_costs": "mean per-trade result (rupees per lot, after costs) > 0; for H1(a) the mean signed move "
                       "(points) > 0 (no costs: it is the underlying)",
        "years": "the same sign in at least 3 of the 4 calendar years 2022-2025 (2026 shown, never counted)",
        "bootstrap": "95 % percentile interval of the mean excludes zero; resample whole sessions (day blocks) "
                     "with replacement, 10,000 draws, seed 20261201",
        "comparisons": "H2, H4 and H6 use the same entries and test the paired difference with the same three "
                       "conditions",
        "applies_to": "H1 (a: each horizon; b; c), H2 (each exit and its difference vs H1), H3 (each bucket), "
                      "H4 (each rule's daily difference), H5 (each group and the difference), H6 (each variant "
                      "and its difference vs H1)",
        "targets_are_not_pass_rules": "average win / average loss >= 1.5 and profit factor >= 1.3 are the owner's "
                                      "targets, reported for every exit; they do not replace the pass rule",
    },
    "multiple_testing": {
        "note": "about 40 pass-rule tests on one history; at 5 % each, about 2 false passes are expected by "
                "chance; the proxy differs from the real rule (no volume filter, time-weighted VWAP)",
        "bonferroni": "each pass is also checked with a Bonferroni interval (alpha = 0.05 / number of pass-rule "
                      "tests actually run); a pass that fails it is labelled WEAK",
        "post_hoc": "a bucket, rule or exit chosen after seeing the results is POST-HOC and only becomes a "
                    "forward / shadow hypothesis with a minimum sample size; nothing goes into the PAPER bot "
                    "without the owner's approval",
    },
    "calibration": {
        "what": "replay the bot's PAPER vwap_ema signals since 9 Nov 2026 with the restated rule on the recorded "
                "futures 5-minute candles (and on the index proxy for the same days)",
        "match": "same direction and candle end within 5 minutes; reported: PAPER signals, replay signals, "
                 "matched, missed (PAPER only), extra (replay only), and for matched trades the PAPER result vs "
                 "the estimated result",
        "limits": "sessions without recorded futures candles (9-11 Nov 2026) are replayed on the proxy only; a "
                  "replay on futures needs the EMA warm-up from the previous recorded session",
    },
}


#: v2 (2026-12-01, before the full-history run): only H6 TRAIL40 changes. Reason: with the 20 % stop, 1 R is 20 % of
#: the premium, so the 2 R target sits at +40 %; a trailing stop that starts at +40 % can never act before that
#: target, so v1 TRAIL40 was the same trade as H2 T2R by construction (seen in the one-month trial, Oct 2025, as
#: identical results). v2 TRAIL40 has no fixed target. Nothing else changes; no full-history result existed.
STUDY_S1: dict[str, Any] = {
    **copy.deepcopy(STUDY_S1_V1),
    "version": STUDY_VERSION,
    "hypotheses": {**STUDY_S1_V1["hypotheses"], "H6": STUDY_S1_V1["hypotheses"]["H6"].replace(
        "TRAIL40 = activation 40 %, step 15 % (both with the 2 R target)",
        "TRAIL40 = activation 40 %, step 15 %, NO fixed target (exit by the trailing stop, the 20 % stop or "
        "15:10) [v2]")},
    "amendment_v2": {
        "registered": "2026-12-01, before the full-history run; only the one-month trial (Oct 2025) had run",
        "change": "H6 TRAIL40 without the 2 R target (TRAIL25 unchanged, still with the 2 R target)",
        "reason": "v1 TRAIL40 could never act: its +40 % trailing start equals the +40 % (2 R) target, so it was "
                  "identical to H2 T2R by construction",
        "v1_fingerprint": "20ba632f7dc37facae187ff108df6af8f0aa9f442bf20a42cd5d8685f675de3e",
    },
}
assert STUDY_S1["hypotheses"]["H6"] != STUDY_S1_V1["hypotheses"]["H6"]


def fingerprint(study: dict[str, Any] = STUDY_S1) -> str:
    """SHA-256 of the canonical JSON of the study design."""
    return hashlib.sha256(json.dumps(study, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


#: the fingerprints recorded in docs/s1-vwap-preregistration.md
V1_FINGERPRINT = "20ba632f7dc37facae187ff108df6af8f0aa9f442bf20a42cd5d8685f675de3e"
REGISTERED_FINGERPRINT = "00a3a2a769031c7b9568162fb93eb8e19f71cdb2ad7383302f0b7ccf6e729e7f"

__all__ = ["FORWARD_FROM", "REGISTERED_FINGERPRINT", "REGISTERED_ON", "STUDY_S1", "STUDY_S1_V1", "STUDY_VERSION",
           "V1_FINGERPRINT", "fingerprint"]
