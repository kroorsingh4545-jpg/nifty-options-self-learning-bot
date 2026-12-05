# Study S8: weak vs strong ORB breakouts - findings

Design `s8.v1`, pre-registered in `docs/s8-breakout-strength-preregistration.md` (commit `691c4da`, before any money
result by strength was computed). Reproduce: `python -m research breakout-strength-study` (report
`s8_breakout_strength_study` in `data/research.db`, run 2026-12-05). Research only: no Upstox call, nothing in the
PAPER bot, strategies, risk limits, configuration or existing tests changed.

All rupee figures are **ESTIMATES** (Black-Scholes, India VIX as volatility, 1 lot, after costs) on the S7 v2 ORB
trades (E1 replica of the bot's rule). **Strength** = how far the breakout close is past the 09:15-09:30 range, as a
share of the range width. As the owner asked, the result is judged by the **per-trade result of the kept trades**,
not by the total.

## The short answer

1. **Skipping weak ORB breakouts does not help. Verdict: FAIL.**
2. **Chosen on 2022-2024:** all 4 candidates passed the training screen; the chosen one skips the weaker half (strength
   at or below 0.21 of the range width). On 2022-2024 the kept trades averaged **-88** per trade against **-192** for
   all trades: +105 per trade better, but still losing.
3. **Tested once on 2025-2026:** the kept trades averaged **-91** per trade against **-96** for all trades: +6 per
   trade, 95 % interval **-368 to +385** (nothing). Better in 2025 (+120 vs -68 per trade) but much worse in 2026
   (-405 vs -129). The kept trades are not profitable either (95 % interval -523 to +349).
4. **The training pattern reversed.** 2022-2024: weak -322, medium -216, strong -39 per trade. 2025-2026: weak **-14**,
   medium -179, strong **-218**. Strong minus weak: +283 in training (95 % interval -110 to +676, not even reliable
   there) and **-203** in the test.
5. **Weak breakouts still fall back more often** (back inside within 30 minutes: training 75 / 58 / 47 %, test 75 / 60 /
   58 % for weak / medium / strong), but that **does not translate into money**: the bot's premium stop and target
   already decide most of the result.
6. **The test years look different:** by the training cut points, 55 % of 2025-2026 breakouts were "weak" (191 of 349)
   against a third in training, so the chosen filter would have removed 71 % of the test trades (the pass rule allows
   at most half). Opening ranges were wider relative to how far the price broke out.

## Numbers

| | 2022-2024 (training) | 2025-2026 (test) |
|---|---|---|
| ORB trades, mean per trade, PF | 500, -192, 0.78 | 349, -96, 0.91 |
| Candidates (skip strength at or below the 25 / 33 / 40 / 50 % point) | kept mean -141 / -127 / -99 / -88 (all eligible) | only the chosen one was tested |
| Chosen: skip strength <= 0.2096 (training median) | 250 removed; kept -88 | 247 of 349 removed (71 %); kept **-91** vs all -96 |
| Kept minus all, per trade (95 % interval) | +105 | **+6 (-368 to +385)** |
| By year | | 2025: kept +120 vs all -68; **2026: kept -405 vs all -129** |
| Profit factor all -> kept | | 0.909 -> 0.911 |

Pass rule (all four needed): kept better per trade in 2025 **and** 2026 - **no**; profit factor improves - yes (barely);
at most half removed - **no** (71 %); 95 % interval above zero - **no**. Profitable label: no.

| Strength third (training cut points) | Training: trades, mean, PF, back inside 30 min | Test: trades, mean, PF, back inside 30 min |
|---|---|---|
| WEAK (<= 0.161) | 167, -322, 0.68, 75 % | 191, -14, 0.99, 75 % |
| MEDIUM | 166, -216, 0.74, 58 % | 87, -179, 0.85, 60 % |
| STRONG (> 0.256) | 167, -39, 0.95, 47 % | 71, -218, 0.79, 58 % |

## What this means

* The S7 observation (weak breakouts fall back more often) is real, but it is not a trading edge for our ORB as the
  bot runs it. Like the narrow-range day filter in S7, a pattern that looked strong on 2022-2024 did not repeat.
* **No shadow period is recommended for this filter.** ORB's problem, found in E1 and again here, is the exit (tight
  premium stop, early trailing) and an entry with no direction edge, not which breakouts are taken.

## Limits

ESTIMATED option prices; about 850 ORB trades in five years (100-200 per strength third and period); the replay only
removes a skipped trade (a real bot might re-arm and take a later signal); 2026 is partial (to 30 Nov); 4 candidates
were screened on training, so the chosen one's training result is optimistic.

## Code

`research/breakout_strength/` (`registration.py`, `study.py`), command `breakout-strength-study` in
`research/__main__.py` (reuses the S7 inputs: session rule, corrected expiry calendar, close-checked daily closes; E1
`our_entries` / `our_exit_long` unchanged). Tests: `tests/unit/test_breakout_strength.py`,
`tests/unit/test_breakout_strength_registered.py`.
