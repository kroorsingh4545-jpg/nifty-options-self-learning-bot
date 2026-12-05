# Study S7: "no-trade day" filter + ORB false breakouts: pre-registration (s7.v1, amended to s7.v2)

> **Amendment s7.v2, registered 2026-12-05, AFTER the v1 full run (its result was seen).** Fingerprint of the
> current design (`STUDY_S7`, version `s7.v2`): **`2f0ebb28b671577b35852bfd89b746d3cff45594e1f0d4c3f613964445922f61`**.
> The v1 design is kept unchanged in the code as `STUDY_S7_V1` (fingerprint below) and its run is reported.
>
> **Only change: the expiry correction applies only to SHORT sessions** (fewer than 370 one-minute bars inside
> 09:15-15:29), i.e. 21 Oct 2025 (Muhurat only) -> 20 Oct 2025. A session excluded only for a stray bar outside
> 09:15-15:29 keeps its expiry.
>
> **Reason:** the v1 rule ("an expiry on a session excluded by the session rule moves to the previous full session")
> moved 21 expiries instead of 1. Twenty were full sessions excluded only for one stray bar (09:07 pre-open bars,
> 24 Mar - 21 Jul 2022; 15:59 post-close bars, 30 Apr and 8 May 2025), and because several excluded sessions came in a
> row, the 2022 ones were moved as far back as 23 Mar 2022. That made the option estimates and the C5 expiry buckets
> around those dates wrong. Found by reading the v1 run's list of corrections.
>
> **Nothing that selects or tests a filter changes** (conditions, buckets, known-at times, split, selection rule,
> pass rule, seed). Because v1's 2025-2026 result was already seen, v2 is a data-correctness rerun, not a fresh
> unseen test; both runs are reported side by side. Reproduce v1 with `day-filter-study --registered-v1`.

## Original registration (s7.v1)

Registered: **2026-12-05**, in its own commit (`293ed1b`), BEFORE any result of the study was computed. Only the
data inventory (which instruments and date ranges are stored) had been looked at.
Design: `research/day_filter/registration.py` `STUDY_S7_V1` (version `s7.v1`).
SHA-256 fingerprint of the v1 design: **`214e792a8bc29cc50bd3def0ff456ccc9282b5719b65e59515fbc58edad6701d`**
(`tests/unit/test_day_filter_registered.py` fails if a design changes without a new version).

Owner idea 4 Dec 2026. Research only: Upstox data already stored, no Upstox call, no change to the PAPER bot, its
strategies, risk limits, configuration or existing tests. LIVE is never enabled. Nothing found here goes into the
PAPER bot without the owner's approval after a shadow period and `/audit-risk`.

## What the filter is allowed to do

It can only **say no**. On a day whose early conditions fall in a "skip" bucket, it removes a strategy's entries
from the moment the condition is known. It never creates, forces, resizes or changes a trade. Thresholds are never
fixed points: each is relative to the day's expected move or to what the market did in the training years.

## Data and trades

* NIFTY 50 and India VIX, Upstox 1-minute and daily candles in the research store, 2022-01-03 .. 2026-11-30.
  Session rule as E1 / S1 (first bar 09:15, last bar 15:29, at least 370 of 375 bars).
* **NIFTY daily closes only through the daily-close check** (`_nifty_daily`, `research.audit.daily_close`): the
  flagged 30 Nov 2026 close 26,150.55 is never used; the day's last 1-minute close stands in.
* **ORB trades** = E1 H4, reused unchanged (`our_entries` + `our_exit_long`). **VWAP+EMA trades** = S1 H1(b),
  reused unchanged (INDEX PROXY signals + `simulate` with the BOT exit). Every signal is its own 1-lot trade,
  rupees per lot after our cost model. **ESTIMATED** option prices (Black-Scholes, India VIX as IV).
* Expiry calendar as E1 / S1, with one correction: an expiry on a session excluded by the session rule (21 Oct 2025,
  Muhurat only) moves to the previous full session (20 Oct 2025). **v2:** only a SHORT session (fewer than 370 bars inside
  09:15-15:29) moves its expiry; see the amendment above.

**Expected move** EM (points) = previous close (close-checked) x previous VIX daily close / 100 / sqrt(252).

## Candidate early-day conditions (no look-ahead)

| ID | Value | Buckets | Known at |
|---|---|---|---|
| C1_GAP | \|09:15 open - previous close\| / EM | SMALL / NORMAL / LARGE | 09:16 |
| C2_OR_WIDTH | (high - low, 09:15-09:29) / EM | NARROW / NORMAL / WIDE | 09:30 |
| C3_ER30 | Kaufman efficiency ratio of the 30 closes 09:15-09:44 | CHOP / MIXED / TREND | 09:45 |
| C3_PULSE | Momentum Pulse label at 09:44 (cutoffs fitted on training sessions) | STRONG_TREND / DEVELOPING / WEAK / RANGE_CHOP | 09:45 |
| C4_VIX_CHANGE | VIX at 09:29 close / previous VIX close - 1 | FALLING / FLAT / RISING | 09:30 |
| C5_EXPIRY | weekly-expiry day (corrected calendar) | EXPIRY / OTHER | before open |
| C6 (forward only) | Upstox 1-minute PCR change 09:15 -> 09:45; GIFT Nifty not available from Upstox | shadow only | 09:46 |

Tercile cut points come from the training sessions (one value per session, 2022-2024) and are reused unchanged on
2025-2026. A condition that cannot be computed is UNKNOWN and never skips. A skip removes only entries whose signal
candle ends at or after the condition's known-at time.

Candidates: **SKIP strategy S when condition C is in bucket b** - 2 strategies x 18 buckets = **36 candidates**.

## Split, selection and pass rule

* **Choose on 2022-2024 only.** A candidate is eligible when on 2022-2024: filtered net above unfiltered in each of
  2022, 2023 and 2024; profit factor improves; removes at most half the trades; removes at least 30 trades; and it is
  selective (the kept trades' mean per trade is above the mean of all). Per strategy, the eligible candidate with the
  largest (mean kept - mean all) is chosen: **at most one filter per strategy, at most 2 filters.** No eligible
  candidate = "no early-day condition matters" for that strategy.
* **Test once on 2025-2026 (unseen).** No re-tuning after seeing it. Both splits are reported.
* **Pass rule (owner's, on 2025-2026):** filtered net after costs above unfiltered in 2025 and in 2026 separately;
  profit factor improves; removes at most half of all trades; the day-block bootstrap 95 % interval of the per-trade
  improvement (0 for a kept trade, -net for a removed one) excludes zero (10,000 draws, seed 20261205).
* **Selectivity check (reported beside the pass rule, not part of it):** the bootstrap 95 % interval of (mean kept -
  mean all). Both strategies lost on average in E1 / S1, so removing *any* share of their trades improves the total; a
  filter that passes the owner's rule but not this check is labelled **PASS (NOT SELECTIVE)**.

## Multiple testing

36 candidates are screened on the training years, so the chosen filter's training numbers are optimistic and are
never evidence. At most 2 filters are tested on 2025-2026; each pass is also checked with a Bonferroni interval
(alpha = 0.05 / filters tested) and labelled **WEAK** if it fails it. Anything chosen after seeing 2025-2026 is
**POST-HOC**, a forward / shadow hypothesis only.

## ORB false breakouts (descriptive, no pass rule)

For every history ORB entry and every recorded `orb_options` signal since 12 Nov 2026: is there a 1-minute close back
inside the opening range within 15 / 30 minutes of the signal candle's end? Reported overall, by year, by breakout
strength (close beyond the range as a share of its width, training terciles WEAK / MEDIUM / STRONG, instead of the
fixed +5 points) and by C1 gap bucket, with the STRONG - WEAK difference and its day-block bootstrap interval; the
estimated trade result of false vs held breakouts; and shadow variant B (30-minute retest) so far beside the D2 ORB
outcomes of the same period.

## Shadow gate design (plan + research code only)

`research.day_filter.gate.decide` returns ALLOW / SKIP per strategy with reasons and the known-at time. Plan: log
it every session for 4-6 weeks ("would have skipped") next to the D2 shadow outcomes, without blocking any trade.
No change to the bot until the owner approves after the shadow period, with `/audit-risk`.

## Risks stated in advance

Overfitting (36 candidates, one history); few trades per bucket; the VWAP+EMA INDEX PROXY (no volume, time-weighted
VWAP); ESTIMATED option prices; 2026 is a partial year (to 30 Nov).
