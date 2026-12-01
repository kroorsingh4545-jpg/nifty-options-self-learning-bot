# Study S1: VWAP + EMA on history: pre-registration (design s1.v1, amended to s1.v2)

> **Amendment s1.v2, registered 2026-12-01, before the full-history run.** Fingerprint of the current design
> (`STUDY_S1`, version `s1.v2`): **`00a3a2a769031c7b9568162fb93eb8e19f71cdb2ad7383302f0b7ccf6e729e7f`**. The v1 design
> is kept unchanged in the code as `STUDY_S1_V1` (fingerprint below).
>
> **Only change: H6 TRAIL40 now has no fixed target** (exit by the trailing stop, the 20 % stop or 15:10). TRAIL25 is
> unchanged (activation 25 %, step 10 %, with the 2 R target).
>
> **Reason:** with the 20 % stop, 1 R is 20 % of the premium, so the 2 R target is at +40 %. A trailing stop that
> starts at +40 % can never act before that target, so v1 TRAIL40 was the same trade as H2 T2R by construction. This
> showed up as identical numbers in the one-month code trial (Oct 2025), which is the only run made so far; no
> full-history result existed when v2 was registered. The trial's numbers are not evidence and are not reported.
>
> **Known data issue (not fixed in this study):** the expiry calendar treats 21 Oct 2025 (Diwali, Muhurat-only
> session) as a weekly expiry because the daily session list contains the Muhurat session; the real expiry moved to
> Monday 20 Oct 2025. It affects the H5 grouping of that week and the estimated days-to-expiry for 14-20 Oct 2025.
> It comes from `research.sessions`, shared with E1, and is noted in the report.

## Original registration (s1.v1)

Registered: **2026-12-01**, in its own commit, BEFORE any result of the study was computed. Only the step-1 data
inventory (which instruments and date ranges exist) had been looked at.
Design: `research/vwap_study/registration.py` `STUDY_S1` (version `s1.v1`).
SHA-256 fingerprint of the design: **`20ba632f7dc37facae187ff108df6af8f0aa9f442bf20a42cd5d8685f675de3e`**
(`tests/unit/test_vwap_study_registered.py` fails if the design changes without a new version).

Owner decision 1 Dec 2026. Research only: Upstox data already stored, no change to the PAPER bot, its strategies,
risk limits, configuration or existing tests. LIVE is never enabled. Nothing found here goes into the PAPER bot
without the owner's approval.

## The data problem, stated plainly

The bot computes VWAP+EMA on **NIFTY futures** 5-minute candles, because VWAP and the volume filter need traded
volume. What we hold:

| Data | Range | Volume |
|---|---|---|
| NIFTY 50 index 1-minute (research store) | 2022-01-03 .. 2026-11-27 | none (an index does not trade) |
| India VIX 1-minute (research store) | 2022-01-03 .. 2026-11-27 | n/a |
| NIFTY futures 1- and 5-minute, recorded by the bot (trading DB) | Nov contract 12-23 Nov 2026, Dec contract 25 Nov 2026 onward | yes |
| Futures history before 12 Nov 2026 | **none** | - |
| PAPER vwap_ema trades / signals (trading DB) | trades from 9 Nov 2026, signals from 16 Nov 2026 | - |

So the history test uses a labelled **INDEX PROXY**: index price, VWAP replaced by the session's time-weighted
average of the typical price (every 5-minute candle weight 1), **no volume filter**. Everything else is the bot's
rule. The ~3 weeks of real futures candles are used to measure how often the proxy and the real rule agree, and
to replay the real PAPER trades. **Cannot be tested on history:** the volume filter, futures basis / roll effects,
real option prices, the option liquidity / spread filters.

## Rules as coded

**Sessions** (as E1): first bar 09:15, last bar 15:29, at least 370 of 375 one-minute bars; every excluded session
listed. 5-minute candles built from the 1-minute bars, aligned to 09:15. Lot 65. Years 2022-2025 tested; 2026
reported separately and never counted.

**Signal** (bot `strategies/vwap_ema.py` and its configuration, restated in `research/vwap_study/signals.py`,
parity-tested against the real strategy): on each closed 5-minute candle, CE when the last 2 candles both close
above VWAP and above EMA20, each close is above the previous one, and the EMA slope is positive; PE is the mirror
image. A signal fires on the transition into the condition and re-arms when it breaks; a setup already true while
warming up does not count. Filters: at most 4 VWAP crosses in the last 12 candles; volume at least 1.2 x the average
of the previous 12 candles (futures only). Entry window: candle end 09:45-14:30 (the 14:45 risk cut-off never binds
because the window closes first). Every signal assumed approved, so at most 2 entries per direction per day.

**Trade, as the bot runs it** (estimated long ATM, 1 lot): ATM strike (step 50), premium band 40-400, buy at the
ask; stop 20 % of premium; target 2 R; trailing stop activates at +15 % of entry and trails 5 % below the peak;
square-off 15:10. Checked on every 1-minute bar exactly as E1 (stop on the adverse extreme first, then target, then
the trail moves; a level gapped through fills at the bar's open). Every signal is its own 1-lot trade.
**H1-GATED** adds the strategy's risk limits in time order: at most 2 open, at most 4 trades a day, no entry within
15 minutes of a losing exit, stop for the day after 3 consecutive losses or at -5,000 per lot.

**Option prices are an ESTIMATE**: Black-Scholes with India VIX as IV, the D3 business-time clock and the nearest
weekly expiry (Thursday until 28 Aug 2025, Tuesday from 2 Sep 2025, holiday-shifted), exactly as E1. Costs: our
cost model (charges, half spread 0.25 % of price, slippage ticks), 2 orders per lot. The E1 approximation
(0.5 x index points x 65 minus costs) is reported beside it as a check.

**R** = (entry fill - initial stop) x 65 rupees per lot.

## Hypotheses

| ID | Question | What is measured |
|---|---|---|
| H1 | Is VWAP+EMA better than a coin flip, and does it make money after costs? | (a) NIFTY move in the signal's direction 15 / 30 / 60 min after the signal: hit rate and mean points; (b) estimated trade result per lot after costs with our exits; (c) H1-GATED |
| H2 | Does the exit, not the entry, decide the result? | same entries: HOLD (20 % stop or 15:10, no target, no trail); 1 R, 2 R, 3 R fixed targets, no trail; each paired vs H1 |
| H3 | Time of day | H1 result for signals before 11:00 / 11:00-12:59 / 13:00 and later |
| H4 | Daily loss count | stop the strategy for the day after 1 loss / after 2 losses vs no stop; paired per day; days cut and the result of the removed trades |
| H5 | Expiry day vs other days | H1 result on weekly-expiry days vs the rest, and the difference |
| H6 | Smaller losses, bigger wins | time stop (exit if not in profit after 15 / 30 min); half exit at +1 R, rest with stop at entry and the bot's trail; later / wider trail (25 % / 10 %, 40 % / 15 %); each paired vs H1 |

For each: trades, win rate, average win and average loss (in R), average win / average loss (owner target >= 1.5),
profit factor after costs (owner target >= 1.3), total and mean per lot, max drawdown, by year, share of the
profit from the top 10 % of days, exit reasons.

**Calibration first:** the PAPER vwap_ema signals since 9 Nov 2026 are replayed on the recorded futures candles
(and on the proxy); same direction and candle end within 5 minutes counts as a match; matched, missed and extra
signals are reported, and the PAPER result is set beside the estimate.

## Pass rule (E1 rule)

Each tested result, rupees per lot after costs (for H1(a) the mean signed index move, which has no costs):

1. the mean per-trade result is above zero;
2. the same sign in at least 3 of the 4 years 2022-2025 (2026 reported separately);
3. the day-block bootstrap 95 % interval of the mean excludes zero (10,000 draws, seed 20261201).

A comparison (H2, H4, H6) uses the same entries and tests the paired difference with the same three conditions.
The owner's targets (win/loss ratio 1.5, profit factor 1.3) are reported but are not the pass rule.

## Multiple testing

About 40 pass-rule tests run on one history; at 5 % each about 2 false passes are expected by chance. Every pass is
also checked with a Bonferroni interval (alpha = 0.05 / tests actually run); a pass that fails it is labelled
**WEAK**. Every variant is reported, including failures. The proxy is not the bot's exact rule. Anything chosen
after seeing the results (a time bucket, a loss rule, an exit) is **POST-HOC** and only becomes a hypothesis for
forward / shadow testing, with a minimum sample size, from 2 Dec 2026 onward.
