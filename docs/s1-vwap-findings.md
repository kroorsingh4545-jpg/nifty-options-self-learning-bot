# Study S1: VWAP + EMA on history - findings (step 3 report)

Study design `s1.v2`, pre-registered in `docs/s1-vwap-preregistration.md` (v1 `29fa005`, v2 `377affc`, both
committed before the full-history run). Reproduce: `python -m research vwap-study` (report `s1_vwap_study` in
`data/research.db`, run 2026-12-01 19:23 IST, 96 s); `--calibrate-only` prints only the PAPER calibration.
Research only. Nothing in the PAPER bot, strategies, risk limits or configuration was changed.

**Two labels apply to everything below:**

* **INDEX PROXY.** The bot trades VWAP+EMA on NIFTY *futures* 5-minute candles with a volume filter. We have no
  futures history before 12 Nov 2026, so history uses the NIFTY *index* (VWAP = time-weighted average of the
  typical price, **no volume filter**). See "How close is the proxy" - it is not the bot's exact rule.
* **ESTIMATE.** Every rupee figure is an estimated long ATM option (Black-Scholes with India VIX as IV), 1 lot of
  65, after our real cost model - not real option prices. Spot-point figures (H1a) are real index moves.

## The short answer

1. **Is VWAP+EMA better than a coin flip? No.** After a signal, NIFTY moved the signal's way 50.5 % (15 min),
   50.9 % (30 min) and 51.0 % (60 min) of the time - 3,486 signals, 2022-2026. The average move is +0.1 / +0.6 /
   +1.8 points; none passes (60 min comes closest: 3 of 4 years positive, 95 % interval -0.1 to +3.7 points).
2. **Does the strategy make money as the bot runs it? No - it reliably loses (ESTIMATE).** 2,846 trades,
   **-127 rupees per trade per lot**, negative in **every** year 2022-2026, 95 % interval -188 to -67 (so the loss
   is not luck). Win rate 52 %, but the average win is 0.73 R against an average loss of 0.99 R; profit factor 0.82.
   With the strategy's own risk limits (H1-GATED, 2,419 trades) it is the same: -126 per trade.
3. **Is the exit the weak part? Yes, but a better exit only reaches break-even.** Same entries, held to the 20 %
   stop or 15:10 (no target, no trailing): **-9 per trade** instead of -127. The improvement (+118 per trade) is
   **WEAK** (3 of 4 years, 95 % interval excludes zero, the multiple-testing interval does not). Even the bot's
   exit loses *before* costs (-14 per trade gross; costs are about 113 per trade). Same picture as the ORB study E1:
   our tight stop + early trailing cuts winners short, and the entry has no direction edge to pay for that.
4. **Time of day does not rescue it.** Before 11:00 -156, 11:00-12:59 -90, from 13:00 -100 per trade; all negative.
5. **"Stop for the day after 1 loss" looks better (WEAK, +106 per day), but only because every trade loses on
   average.** Fewer trades = smaller losses. It removed 878 trades (-1,01,310 in total) and cut 470 days, 228 of
   which would have ended better without the cut. Stop after 2 losses: no difference (-4 per day).
6. **Expiry day vs other days: no reliable difference** (-88 vs -128 per trade). Only 92 of 721 expiry-day signals
   could be traded: 629 were refused because the estimated ATM premium was below the bot's 40-rupee band.
7. **Owner goal "smaller losses, bigger wins":** wider exits reach the win/loss target (hold: 2.36, 3 R target:
   1.95, trail from +40 %: 1.73, 2 R target: 1.63; target >= 1.5) but **no variant reaches profit factor 1.3**; the
   best is 0.99 (hold). Time stops (15 / 30 min) shrink losses (avg loss 0.56 / 0.66 R) but also wins; still
   -97 / -110 per trade. Half exit at +1 R is reliably *worse* than the bot's exit (-11 per trade).
8. **Result of the pass rule: 31 tests, 0 PASS, 2 WEAK, 29 FAIL.** At 5 % about 1.5 false passes are expected by
   chance, so 2 WEAK results are not evidence of an edge.
9. **Real PAPER since 9 Nov 2026: 23 trades, net +2,105 rupees** (real fills). Far too few trades to judge: the
   history estimate (-127 x 23 = about -2,900) and +2,105 are both well inside the normal spread for 23 trades.

## Step 1: data

| Item | Value |
|---|---|
| Source | Upstox NIFTY 50 index and India VIX 1-minute candles, research store |
| Range | 2022-01-03 to 2026-11-30 (1,217 sessions in store) |
| Sessions used (registered rule) | **1,121** (2022: 163, 2023: 245, 2024: 246, 2025: 243, 2026: 224) |
| Excluded | 96: 84 sessions Mar-Jul 2022 with a 09:07 pre-open bar, 5 in Apr-May 2025 with stray 15:59 bars, 7 special sessions (Muhurat x5, Saturday half sessions x2) - the same rule and list as E1 |
| Missing minutes in used sessions | NIFTY 7 in 5 sessions (worst 2022-03-07: 3); VIX 4 in 4 sessions |
| Weekend sessions used | 2024-01-20, 2025-02-01, 2026-02-01 |
| NIFTY futures 1-/5-minute with volume | **only** what the bot recorded: Nov contract 12-23 Nov 2026 (8 sessions), Dec contract 25 Nov - 1 Dec 2026 (5 sessions) |
| Older futures history | **none.** Upstox's expired-instruments API (expired futures candles) answered HTTP 401 `UDAPI1149` "available exclusively with an Upstox Plus plan" (checked 2026-12-01, 1 call); owner decision: no Upstox Plus for now |
| PAPER vwap_ema | 26 signals (from 16 Nov), 23 trades (from 9 Nov 2026) |

**Cannot be tested on history:** the volume filter, futures basis and roll effects, real option prices, the
option liquidity / spread filters, the bot's EMA seeding from the previous futures session.

Known issue (pre-existing, shared with E1, not fixed): the session list contains the 21 Oct 2025 Muhurat session,
so the expiry calendar treats 21 Oct 2025 as that week's expiry instead of Mon 20 Oct 2025. It affects the H5
grouping of 20 Oct 2025 and the days-to-expiry of the option estimates on 14-20 Oct 2025 (a handful of trades).

## Calibration: how close are the replay and the proxy?

| Comparison | Matched | Found | Reading |
|---|---|---|---|
| PAPER signals vs the bot's rule replayed on the recorded **futures** candles | 23 | 88 % of PAPER, 92 % of replay | **the rule restatement is close** (5 differences: 25 Nov 11:00 is the Dec contract's first session, where the replay starts with a cold EMA; 18-19 Nov 13:10 / 13:50 PAPER-only and 09:45 / 10:50 replay-only are not explained yet) |
| PAPER trades vs futures replay | 19 | 86 % of PAPER, 63 % of replay | the replay assumes every signal is approved; the bot's gate / approvals took fewer |
| Futures rule (with volume filter) vs **index proxy**, 12 days | 12 | 44 % of real, 35 % of proxy | **poor** |
| Futures rule **without** volume filter vs index proxy | 25 | 81 % of real, 74 % of proxy | good |
| PAPER trades vs proxy | 6 | 30 % of PAPER | poor |

What this means: the proxy reproduces the price part of the rule (VWAP, EMA20, 2 closes) well, but the **volume
filter changes which candle fires** - it does not just remove a few signals, it shifts entries by one or more
candles, and then the re-arm logic picks different later signals. **So the history result is about "VWAP+EMA
without the volume filter, on the index", not about the bot's exact entries.** Whether the volume filter adds an
edge is untestable until we have much more recorded futures data.

## Step 2: results (ESTIMATED long ATM, 1 lot, after costs; per-trade rupees)

Pass rule (E1): mean > 0, same sign in >= 3 of the 4 years 2022-2025, day-block bootstrap 95 % interval excludes
zero; a pass that fails the Bonferroni interval (alpha 0.05 / 31) is WEAK. 2026 is shown but never counted.
640 signals were not traded because the estimated premium was outside the bot's 40-400 band (629 of them on
weekly-expiry days).

### H1: the bot's rule

| | Trades | Rs / trade | Win % | Avg win R | Avg loss R | Win/loss | PF | Max DD | 2022 | 2023 | 2024 | 2025 | 2026 | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| H1 bot exit | 2,846 | **-127** | 52.4 | 0.73 | -0.99 | 0.75 | 0.82 | 3,80,133 | -198 | -62 | -147 | -126 | -121 | FAIL (reliably negative) |
| H1-GATED (strategy limits) | 2,419 | -126 | 52.6 | 0.74 | -1.00 | 0.74 | 0.82 | 3,22,523 | -240 | -46 | -152 | -136 | -85 | FAIL (reliably negative) |

H1 exits: 1,371 trailing stops, 1,200 stops, 72 targets, 203 square-offs. The trailing stop (starts at +15 %,
trails 5 % under the peak) closes most winners early: only 72 of 2,846 trades ever reached the 2 R target.

H1a direction (real index points, no costs): 15 min hit 50.5 %, +0.11 pts (FAIL); 30 min 50.9 %, +0.62 (FAIL);
60 min 51.0 %, +1.78, interval -0.14 to +3.70, years 2022 +2.5 / 2023 -1.4 / 2024 +4.3 / 2025 +0.3 (FAIL).

### H2 and H6: same entries, other exits (each paired against H1)

| Exit | Rs / trade | Win % | Win/loss | PF | Years + (22-25) | vs H1, Rs / trade | Paired verdict |
|---|---|---|---|---|---|---|---|
| HOLD: 20 % stop or 15:10, nothing else | **-9** | 29.6 | **2.36** | 0.99 | 2 | **+118** (interval +7 to +232) | **WEAK** (3 of 4 years) |
| 1 R target, no trail | -155 | 46.7 | 0.91 | 0.80 | 0 | -28 (reliably worse) | FAIL |
| 2 R target, no trail | -110 | 35.1 | 1.63 | 0.88 | 0 | +17 | FAIL |
| 3 R target, no trail | -66 | 32.3 | 1.95 | 0.93 | 2 | +61 | FAIL |
| TIME15: out if not in profit after 15 min | -97 | 37.7 | 1.34 | 0.81 | 0 | +31 | FAIL |
| TIME30: same after 30 min | -110 | 41.7 | 1.13 | 0.81 | 0 | +17 | FAIL |
| HALF: half out at +1 R, rest stop at entry + bot trail | -138 | 52.4 | 0.73 | 0.80 | 0 | -11 (reliably worse) | FAIL |
| TRAIL25: trail starts +25 %, 10 % under peak (2 R target kept) | -97 | 42.4 | 1.20 | 0.88 | 0 | +30 (4 of 4 years) | FAIL |
| TRAIL40: trail starts +40 %, 15 % under peak, no target (v2) | -59 | 35.1 | 1.73 | 0.94 | 2 | +68 | FAIL |

No exit makes the strategy profitable (none passes on its own; best HOLD -9, interval -141 to +123). HOLD by year:
2022 -178, 2023 +75, 2024 +177, 2025 -141, 2026 -29 - it depends on whether the year had long trend days.
Approximation check (HOLD, total): Black-Scholes -26,879 vs the E1 shortcut (0.5 x points x 65 - costs) +67,297.
The gap (about 33 rupees per trade) is time decay over the holding period, which the shortcut ignores.

### H3: time of day (bot exit)

| Signal time | Trades | Rs / trade | Win % | 95 % interval | Verdict |
|---|---|---|---|---|---|
| before 11:00 | 1,566 | -156 | 51.5 | -240 to -72 | FAIL (reliably negative) |
| 11:00-12:59 | 1,000 | -90 | 54.6 | -190 to +7 | FAIL |
| 13:00 and later | 280 | -100 | 49.3 | -285 to +95 | FAIL |

### H4: daily loss count (bot exit, paired per day over the 954 days with at least one trade)

| Rule | Rs / trade left | Days cut | Trades removed | Their total | Paired, Rs / day | Verdict |
|---|---|---|---|---|---|---|
| no stop (H1) | -127 | - | - | - | - | - |
| stop after 1 loss | -132 | 470 | 878 | -1,01,310 | **+106** (interval +12 to +202, 4 of 4 years) | **WEAK** |
| stop after 2 losses | -141 | 177 | 252 | +3,546 | -4 | FAIL |

Read this carefully: the per-trade result of the trades that are *left* does not improve (-132 vs -127). The day
total improves only because a strategy that loses about 127 per trade loses less when it trades less. 228 of the
470 cut days would have ended better without the cut. This is not evidence that a loss predicts the next loss.

### H5: expiry day

| | Trades | Rs / trade | Win % | Verdict |
|---|---|---|---|---|
| weekly-expiry days | 92 | -88 | 46.7 | FAIL |
| other days | 2,754 | -128 | 52.6 | FAIL (reliably negative) |
| difference | | +41 (interval -106 to +181) | | FAIL |

Expiry calendar: Thursday until 28 Aug 2025, Tuesday from 2 Sep 2025, holiday-shifted to the previous trading day.

### All 31 pass-rule tests

0 PASS, 2 WEAK (`H2_HOLD_minus_H1` +118, Bonferroni interval -49 to +297; `H4_STOP1_minus_none` +106, Bonferroni
interval -55 to +260), 29 FAIL. Reliably **negative** (95 % interval entirely below zero): H1b, H1c, H2 T1R, H2 T2R,
H6 TIME15, TIME30, HALF, TRAIL25, H3 before 11:00, H5 other days, and the paired T1R-minus-H1 and HALF-minus-H1.

## What this means, in plain words

* **The entry is close to a coin flip.** Two closes above VWAP and the 20-EMA do not tell us where NIFTY goes next
  any better than chance, at least on the index without the volume filter. D4, D7 and E1 found the same for the ORB.
* **The exit is the weak part, but fixing it is not enough.** With a coin-flip entry, our exit (tight 20 % stop,
  trail from +15 %) turns a break-even entry into a steady loss: it takes the small wins and keeps the full losses.
  Wider exits get the "bigger wins than losses" shape the owner wants (win/loss up to 2.4), but win less often, and
  overall still do not beat costs (best profit factor 0.99).
* **Neither a time-of-day window nor a loss-count rule creates an edge.** They only change how much a losing rule
  trades.

## Hypotheses for forward / shadow testing (ALL POST-HOC)

These were chosen after seeing the results, so they are hypotheses only, to be checked on new data from
2 Dec 2026 onward, side by side with the PAPER signals (no change to the PAPER bot). Minimum samples are rough
80 %-power estimates from the history's own spread (two-sided 5 %), assuming the history effect is real:

| # | Hypothesis | Measured as | Minimum sample |
|---|---|---|---|
| F1 | Exit HOLD (20 % stop or 15:10, no target / trail) beats the bot's exit on the same VWAP+EMA signals | paired difference per trade, real recorded option quotes | about **5,000 trades** (+118 effect, about 3,000 spread) |
| F2 | VWAP+EMA direction over 60 min is better than a coin flip with the **real futures + volume filter** | signed NIFTY points after each PAPER signal | about **8,000 signals** (+1.8 pts effect, about 58 pts spread) |
| F3 | Stopping for the day after 1 loss improves the day total | paired per day | about **1,500 days** with a loss |
| F4 | The option ESTIMATE matches real prices (needed before trusting any rupee figure here) | estimated vs recorded option_quotes premium at entry and exit of each PAPER trade | 50-100 trades (a few weeks) |

At the bot's 2-3 VWAP+EMA trades a day, F1-F3 need many years; **F4 is the only one that can be answered soon**,
and the futures recording keeps building the data that F2 needs. Honest reading: history gives **no reason to keep
VWAP+EMA as it is**, and no tested variant is good enough to propose for PAPER. Any change to the PAPER strategy is
the owner's decision and needs backtest + walk-forward + out-of-sample + `/audit-risk` first.

## Risks and limits

* **Proxy data.** Index, not futures; no volume filter; only 44 % of the real rule's signals are found by the proxy
  on the 12 days where both exist. The conclusions are about the price rule, not the bot's exact entries.
* **Estimated option prices.** Black-Scholes with VIX as IV, no skew, no real bid/ask; the 40-400 premium band
  refused 640 signals, 629 of them on expiry days. Real premiums near expiry move differently (gamma, IV crush).
* **Costs** are our cost model (about 113 rupees per round trip at the median premium); real slippage on fast
  candles may be larger, which would make every result worse.
* **Overfitting / multiple testing.** 31 tests on one history; 2 WEAK results is about what chance alone gives.
  Variants were chosen in advance (v2 changed only TRAIL40, before the full run, because v1 was identical to 2 R).
* **One 5-year period** (2022-2026), one market regime mix; no 2020-2021 (COVID trend years).
* **PAPER sample** (23 trades, +2,105) is too small to confirm or contradict the history.
