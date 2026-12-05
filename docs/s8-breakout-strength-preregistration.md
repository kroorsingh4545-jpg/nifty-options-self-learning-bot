# Study S8: weak vs strong ORB breakouts: pre-registration (s8.v1)

Registered: **2026-12-05**, in its own commit, BEFORE any money result by breakout strength was computed.
Design: `research/breakout_strength/registration.py` `STUDY_S8` (version `s8.v1`).
SHA-256 fingerprint: **`e2f9280fdc883e968a7fb93798c811c5b1320c416707554605f9383263312cb8`**
(`tests/unit/test_breakout_strength_registered.py` fails if the design changes without a new version).

Owner decision 5 Dec 2026, after study S7. Research only: stored Upstox data, no Upstox call, no change to the PAPER
bot, its strategies, risk limits, configuration or existing tests. LIVE is never enabled.

## What was already seen (from S7)

How often ORB breakouts of each strength third closed back inside the opening range (2022-2026 pooled: weak 75 %,
strong 46 % within 30 minutes), the 2022-2024 cut points of those thirds (0.165 and 0.265 of the range width), and that
breakouts which fell back lost money in hindsight. **Not seen: the estimated trade result by strength, in any period.**

## The question and the rule

**Does skipping weak ORB breakouts make the remaining trades better per trade?** Strength = how far the signal close is
past the 09:15-09:29 range, as a share of the range width (known at the signal; no look-ahead). The filter only
skips a signal; it never adds or changes a trade.

* Trades: the S7 v2 ORB trades, unchanged (E1 replica of the bot's rule, ESTIMATED long ATM option, 1 lot, after
  costs; daily closes only through the close check).
* Candidates (4): skip a signal whose strength is at or below the 25 %, 33.3 %, 40 % or 50 % point of the 2022-2024
  strengths.
* **Primary metric: the per-trade result after costs of the KEPT trades, not the total.** Skipping trades of a losing
  strategy always flatters the total.

## Choice on 2022-2024, one test on 2025-2026

* Eligible on 2022-2024: kept mean per trade above the unfiltered mean in each of 2022, 2023, 2024; profit factor
  improves; at most half removed; at least 30 removed. Chosen: the eligible candidate with the largest (kept mean -
  unfiltered mean). None eligible = "strength does not help".
* **Pass rule on 2025-2026:** kept mean per trade above the unfiltered mean in 2025 AND in 2026 separately; profit
  factor improves; at most half the trades removed; day-block bootstrap 95 % interval of (kept mean - unfiltered mean)
  above zero (10,000 draws, seed 20261206).
* **Profitable label:** the kept trades' own mean per trade and its 95 % interval. **PASS AND PROFITABLE** when that
  interval is above zero; **PASS (STILL LOSING)** when the pass rule holds but the kept trades do not reliably make
  money.
* Also reported: results by strength third (train and test), STRONG - WEAK per trade on 2025-2026 with its interval,
  back-inside rates by third.

## Multiple testing and limits

4 candidates are screened on 2022-2024; one is tested on 2025-2026. Anything chosen after seeing 2025-2026 is
POST-HOC. Limits: the replay only removes a skipped trade (in the bot a skipped signal could leave the direction armed
for a later one, never added here); ESTIMATED option prices; about 850 ORB trades in five years; 2026 is partial.
A pass only allows a forward shadow log with the owner's approval; nothing goes into the PAPER bot without the owner's
approval and `/audit-risk`.
