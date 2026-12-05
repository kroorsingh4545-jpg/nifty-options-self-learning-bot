# Study S7: "no-trade day" filter + ORB false breakouts - findings

Design `s7.v2` (pre-registered `293ed1b`; amendment `ba66aa6`, see below), `docs/s7-day-filter-preregistration.md`.
Reproduce: `python -m research day-filter-study` (report `s7_day_filter_study` in `data/research.db`, run 2026-12-05,
about 40 s) and `--registered-v1` for the original v1 run (`s7_day_filter_study_v1`). Research only: no Upstox call,
nothing in the PAPER bot, strategies, risk limits, configuration or existing tests was changed.

**Labels that apply to everything below:** rupee figures are **ESTIMATES** (Black-Scholes option prices with India VIX
as the volatility, 1 lot of 65, after our real cost model), not real option prices. VWAP+EMA on history uses the
**INDEX PROXY** (no futures history: time-weighted VWAP, no volume filter), as in S1. ORB uses the parity-tested copy
of the bot's rule, as in E1. NIFTY daily closes come only through the daily-close check: the wrong 30 Nov 2026 close
(26,150.55) was never used; the 15:29 close (25,971.55) stood in.

## The short answer

1. **No early-day condition reliably tells us to stay out.** We tried 6 conditions (gap, opening-range width, first
   30 minutes trend-vs-chop in two ways, VIX change, expiry day) in 36 "skip" versions. Each strategy's best filter
   was chosen on 2022-2024 and tested once on 2025-2026: **both failed.**
2. **The chosen filter was the same for both strategies: skip the day when the 09:15-09:30 range is NARROW** (in the
   narrowest third, measured against the day's expected move). On 2022-2024 it looked excellent: the skipped ORB
   trades averaged -354 rupees, the skipped VWAP+EMA trades -225. **On 2025-2026 the effect disappeared:** the
   skipped trades averaged only -37 (ORB) and -25 (VWAP+EMA), *better* than the strategies' averages (-96, -122). In
   2025-2026 the worst days were the *normal*-range days, not the narrow ones. The pattern did not repeat, which is
   what overfitting to noise looks like.
3. **A trap to keep in mind:** both strategies lose on average (ORB -153 per trade, VWAP+EMA -126 over 2022-2026). So
   removing *any* trades makes the total look better. The VWAP+EMA filter did improve the total in both 2025 and 2026,
   but only for that reason: it removed trades that were *better* than average, its profit factor got worse, and the
   improvement (+3 rupees per trade, 95 % interval -28 to +35) is indistinguishable from zero.
4. **ORB false breakouts are common, and breakout strength matters a lot.** About 62 % of our ORB breakouts close back
   inside the opening range within 30 minutes (48 % within 15 minutes). Weak breakouts (closing just past the range)
   fail 75 % of the time; strong ones 46 %. The difference (-29 points, 95 % interval -36 to -22) is far from chance.
   Gap size makes no clear difference. This is descriptive, not yet a tested rule (see "What next").
5. **Recorded since mid-November:** 15 real ORB signals, 8 back inside the range within 30 minutes (53 %); the D2
   shadow on real quotes shows 13 ORB trades, -12,590 rupees in total. Shadow variant B has only 3 trades, all from
   before its registration: nothing to compare yet.
6. **Recommendation:** do **not** put the narrow-range filter into the bot, not even as a shadow rule worth waiting
   for. If we pursue a filter, the better lead is **breakout strength** for ORB. It needs its own pre-registered
   study (call it S8) before any shadow period. The shadow-gate code is built and works (`day-gate`); it would only
   be worth logging daily for a filter that passed.

## Data

| | |
|---|---|
| Full sessions used | 1,121 (2022-01-03 .. 2026-11-30): 654 training (2022-2024), 467 test (2025-2026); 96 excluded by the E1/S1 session rule |
| ORB trades | 849 (500 training, 349 test); 174 signals refused by the premium band (40-400) |
| VWAP+EMA trades | 2,843 (1,629 training, 1,214 test); 643 refused by the premium band |
| Check vs earlier studies | E1 had 840 ORB trades, S1 2,846 VWAP+EMA trades: same code, a few more sessions, corrected expiry calendar |
| Expected daily move (EM) | previous close x previous VIX / 100 / sqrt(252), e.g. 26,000 at VIX 12 = about 197 points |

**Without any filter (ESTIMATE, rupees per trade per lot):**

| Strategy | 2022-2024 | 2025-2026 | 2022 | 2023 | 2024 | 2025 | 2026 |
|---|---|---|---|---|---|---|---|
| ORB | -192 (PF 0.78) | -96 (PF 0.91) | -255 | -316 | -39 | -68 | -129 |
| VWAP+EMA | -130 (PF 0.80) | -122 (PF 0.85) | -198 | -62 | -147 | -123 | -121 |

## Step 1: early-day conditions, bucket by bucket

Thresholds are relative: the bucket cut points are the thirds of what happened on the 2022-2024 sessions, and the
same cut points are used on 2025-2026. Only trades the filter could act on are counted (signal at or after the time
the condition is known; 324 of the 849 ORB trades start before 09:45, so the two 09:45 conditions cannot touch
them).

**ORB, mean rupees per trade (trades) - training 2022-2024 / test 2025-2026:**

| Condition (known at) | Bucket 1 | Bucket 2 | Bucket 3 | Bucket 4 |
|---|---|---|---|---|
| C1 gap vs EM (09:16) | SMALL -212 (166) / -36 (125) | NORMAL -95 (178) / -193 (113) | LARGE -283 (156) / -67 (111) | |
| C2 opening range vs EM (09:30) | NARROW -354 (177) / -37 (55) | NORMAL -223 (167) / -233 (114) | WIDE +24 (156) / -28 (180) | |
| C3 efficiency ratio 09:15-09:45 (09:45) | CHOP -315 (127) / -21 (74) | MIXED -116 (120) / -216 (81) | TREND -360 (69) / -15 (54) | |
| C3 Momentum Pulse (09:45) | STRONG_TREND -291 (21) / -345 (22) | DEVELOPING +361 (33) / +591 (22) | WEAK -280 (205) / -185 (131) | RANGE_CHOP -477 (57) / -30 (34) |
| C4 VIX change to 09:30 | FALLING -311 (165) / -66 (130) | FLAT -143 (154) / +96 (91) | RISING -127 (181) / -264 (128) | |
| C5 expiry day | EXPIRY +62 (23) / -288 (27) | OTHER -205 (477) / -80 (322) | | |

**VWAP+EMA, same layout:**

| Condition | Bucket 1 | Bucket 2 | Bucket 3 | Bucket 4 |
|---|---|---|---|---|
| C1 gap | SMALL -160 (531) / -55 (434) | NORMAL -129 (558) / -137 (395) | LARGE -101 (540) / -181 (385) | |
| C2 opening range | NARROW -225 (529) / -25 (148) | NORMAL -133 (545) / -304 (413) | WIDE -36 (555) / -29 (653) | |
| C3 efficiency ratio | CHOP -180 (541) / -109 (345) | MIXED -150 (558) / -128 (449) | TREND -57 (530) / -126 (420) | |
| C3 Momentum Pulse | STRONG_TREND -57 (225) / +16 (231) | DEVELOPING -106 (187) / -82 (112) | WEAK -157 (995) / -169 (713) | RANGE_CHOP -105 (222) / -139 (158) |
| C4 VIX change | FALLING -73 (525) / -162 (452) | FLAT -185 (511) / -94 (312) | RISING -133 (593) / -101 (450) | |
| C5 expiry day | EXPIRY -36 (37) / -123 (55) | OTHER -132 (1,592) / -122 (1,159) | | |

What these tables say, in plain words:

* **Almost every bucket loses**, in both periods. There is no "good day" type to keep, only "worse" and "less bad".
* **The ranking of buckets changes between the periods.** The worst training bucket is rarely the worst test bucket:
  ORB's NARROW range (-354 -> -37), CHOP (-315 -> -21), FALLING VIX (-311 -> -66); VWAP+EMA's NARROW range
  (-225 -> -25). That is the main reason no filter survives.
* **Expiry days:** few trades remain, because most expiry-day signals are refused (estimated ATM premium below 40).
  ORB on expiry days flips from +62 to -288 per trade; nothing stable.
* One cell stands out: **ORB on Momentum Pulse DEVELOPING days** is positive in both periods (+361 on 33 trades,
  +591 on 22). It is tiny, it was not a pre-registered "skip" candidate (a filter that only says no would have to skip
  every *other* day, about 95 % of trades), and with 36 cells per period one such cell is expected by chance. It is a
  POST-HOC observation for forward tracking only.
* The 2025-2026 test years had fewer narrow-range days relative to the expected move (55 ORB trades vs 177): the
  same relative cut points do not mean the same share of days in a different period.

## Step 1 result: choice on 2022-2024, one test on 2025-2026

Of 36 candidates, 13 passed the training screen (better in each of 2022, 2023, 2024; better profit factor; removes at
most half; at least 30 trades removed; kept trades better per trade). The most selective one per strategy was chosen:

| Filter (chosen on 2022-2024) | Training: trades removed, their mean | Test 2025-2026: removed | 2025 | 2026 | PF before -> after | Per-trade improvement (95 % interval) | Verdict |
|---|---|---|---|---|---|---|---|
| SKIP ORB when the opening range is NARROW | 177 of 500, -354 | 55 of 349 (mean -37) | +7,971 | **-5,941** | 0.909 -> **0.899** | +5.8 (-92 to +100) | **FAIL** |
| SKIP VWAP+EMA when the opening range is NARROW | 529 of 1,629, -225 | 148 of 1,214 (mean -25) | +2,350 | +1,282 | 0.846 -> **0.832** | +3.0 (-28 to +35) | **FAIL** |

Owner's pass rule: better in 2025 AND 2026, profit factor improves, removes at most half, 95 % interval excludes zero.
ORB fails three of the four; VWAP+EMA fails two (profit factor and interval). The extra selectivity check (are the
skipped trades worse than the kept ones?) fails for both: -119 to +92 (ORB) and -48 to +21 (VWAP+EMA).

### The amendment (v1 -> v2), stated plainly

The first run (v1) used an expiry-calendar correction meant only for 21 Oct 2025 (Muhurat session). Reading that run's
list of corrections showed it had moved **21** expiries: 20 more were ordinary full sessions that the session rule
excludes only because of one stray bar (a 09:07 bar on many days between 24 Mar and 21 Jul 2022; a 15:59 bar on 30 Apr
and 8 May 2025), and the 2022 ones were moved as far back as 23 Mar 2022. That made the option estimates and expiry
buckets around those dates wrong. v2 (registered in its own commit before it was run) applies the correction only to a
genuinely short session. **Nothing that chooses or tests a filter changed, but the v1 test result had been seen**, so
v2 is a corrected rerun, not a fresh unseen test. Both runs agree:

| | v1 (as registered) | v2 (corrected calendar) |
|---|---|---|
| Expiries corrected | 21 | 1 (21 Oct 2025 -> 20 Oct 2025) |
| Trades ORB / VWAP+EMA | 847 / 2,834 | 849 / 2,843 |
| Eligible on training | 12 of 36 | 13 of 36 |
| Chosen filters | NARROW opening range, both | the same |
| ORB test | FAIL (+6.3 per trade, -92 to +99) | FAIL (+5.8, -92 to +100) |
| VWAP+EMA test | FAIL (+3.0, -29 to +35) | FAIL (+3.0, -28 to +35) |

### Multiple testing

36 candidates were screened on the training years, so the chosen filters' training numbers are optimistic by
construction. Only 2 filters reached the test; neither passed even the plain 95 % interval, so the Bonferroni check
(97.5 % interval for 2 tests) is not needed to reject them.

## Step 2: ORB false breakouts

"False" = a 1-minute close back inside the 09:15-09:30 range within 15 / 30 minutes after the breakout signal.
"Strength" = how far the signal close is past the range, as a share of the range width (the bot uses a fixed +5
points instead). Strength thirds come from 2022-2024: WEAK below 0.165 of the width, STRONG above 0.265.

| History, 1,023 ORB breakouts | Back inside within 15 min | within 30 min |
|---|---|---|
| All | 48.3 % | 61.8 % |
| 2022 / 2023 / 2024 / 2025 / 2026 | 47 / 45 / 46 / 49 / 56 % | 58 / 59 / 60 / 61 / 70 % |
| WEAK breakouts (436) | 62.4 % | **74.5 %** |
| MEDIUM (308) | 42.9 % | 58.1 % |
| STRONG (279) | 32.3 % | **45.9 %** |
| STRONG minus WEAK (95 % interval) | -30.1 points (-37.2 to -23.0) | -28.7 points (-35.7 to -21.7) |
| SMALL / NORMAL / LARGE gap days | 48.6 / 45.6 / 50.9 % | 58.7 / 61.6 / 65.5 % |
| LARGE minus SMALL gap (95 % interval) | | +6.8 points (-0.5 to +13.9): not clear |

* **Strength matters clearly; gap size does not** (not clearly).
* What a false breakout costs (ESTIMATE): ORB trades whose breakout fell back inside within 30 minutes averaged
  **-640** rupees (537 trades); the others +685 (312). This uses hindsight, so it is not a rule, only the size of the
  problem.
* False breakouts were more common in 2026 (70 % within 30 minutes).

**Recorded data (the bot's own NIFTY candles, 16 Nov - 4 Dec 2026):** 15 `orb_options` signals; 8 fell back inside
within 15 and within 30 minutes (53 %); by strength WEAK 4 of 8, MEDIUM 2 of 3, STRONG 2 of 4. Far too few to say
anything. **D2 shadow (real recorded quotes):** 13 ORB trades from 13 Nov to 1 Dec, all filled, -12,590 rupees
(-968 per trade). **Shadow variant B (30-minute retest):** 3 trades (13, 16, 17 Nov), -8,217 rupees in total, all from
*before* its registration, so none count; no comparison is possible yet (B fires rarely by design).

## Step 3: the shadow gate (built, not switched on)

* `research/day_filter/gate.py` `decide(...)`: from a day's condition buckets and the chosen filters, it returns
  **ALLOW / SKIP per strategy**, the time from which a skip would apply and the reasons. An UNKNOWN condition never
  skips, and nothing acts before its condition is known. It can only say no and cannot reach an order: the architecture tests forbid research
  code from importing `execution`, `risk`, `runtime` or `dashboard`, and the bot never imports research.
* `python -m research day-gate --day 2026-11-27` prints the decision for a stored session, with the filters chosen by
  the latest study report. Example: *ORB ALLOW, VWAP_EMA ALLOW (opening range NORMAL; skip only on NARROW)*.
* **Shadow plan (if the owner wants it):** after `history` in the daily research run, log `day-gate --day <today>`
  every session for 4-6 weeks as a "would have skipped" record next to the D2 shadow outcomes, then compare the
  skipped days' real-quote results with the rest. It never blocks a trade, and nothing changes in the bot without the
  owner's approval and `/audit-risk`. **Given that both filters failed, I do not recommend spending the shadow period
  on them.**
* **C6 (forward only, designed, not running):** the change in Upstox's 1-minute PCR from 09:15 to 09:45 (from the
  daily `pcr-oi` download, available after 15:40, so only as a next-day record). Buckets would be the thirds of the
  first 60 forward sessions. GIFT Nifty is not available from Upstox, so it is not designed.

## What next (owner's decision)

* **Park the day filter.** Six conditions on almost five years gave nothing that survives an unseen test.
* **If anything, pre-register S8: ORB breakout strength.** For example: "skip an ORB signal whose close is less than
  0.165 of the range width beyond the range" (the training third), chosen and tested the same way (2022-2024 / 2025-
  2026, owner's pass rule plus the selectivity check), then shadow-logged. It is promising only because weak breakouts
  fall back much more often; whether skipping them improves the *money* result has **not** been tested here.
* The ORB DEVELOPING-day observation is POST-HOC; at most a forward tracking note.

## Risks and limits

* **Overfitting:** 36 candidates on one history; the training numbers of the chosen filters are optimistic by design,
  and the test confirmed it.
* **Few trades per bucket:** ORB has about 170 trades per bucket over three training years, and 20-60 in some cells.
* **Proxy data:** VWAP+EMA history is an index proxy (no volume filter, time-weighted VWAP); ORB is the index rule.
* **Estimated option prices:** Black-Scholes with VIX as the volatility; real fills, skew and spreads differ.
* **v1 was seen before v2:** the corrected run is not a fresh unseen test (both agree, so this changes nothing here).
* **2026 is a partial year** (to 30 Nov) and research history ends 30 Nov; the recorded data run to 4 Dec.

## Code (research only)

`research/day_filter/`: `registration.py` (design v1 + v2, fingerprints), `conditions.py` (early-day values and
buckets), `study.py` (bucket tables, selection, test, pass rule, selectivity check), `false_breakouts.py`, `gate.py`.
`research/__main__.py`: commands `day-filter-study` (`--registered-v1`, `--json`) and `day-gate --day`. It reuses
E1 (`our_entries`, `our_exit_long`, `Pricer`, `Fills`) and S1 (`vwap_ema_signals`, `entry_of`, `simulate` with the
BOT exit) unchanged, and `_nifty_daily` for every daily close. Tests: `tests/unit/test_day_filter.py`,
`tests/unit/test_day_filter_registered.py`.
