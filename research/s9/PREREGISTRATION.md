# S9 — Honest ML direction test: pre-registration

Written and committed **before** any 2026 result is computed or looked at. The
2026 TEST is run **once**, by one command, after this file and the code are
committed. Nothing below is changed after that run; anything added later is
labelled POST-HOC and never changes the verdict.

Task: `scratch/tasks/s9-ml-direction-study.txt` (owner, 19 Dec 2026).
Research only: nothing here changes the bot, its strategies, risk, configuration
or dashboard, and the existing ML filter and regime classifier stay off.

## 1. Question

Can any ML model predict NIFTY's direction over the next 30 minutes better
than a coin flip, after costs, on data it has never seen?

## 2. Data (already in `data/research.db`; no Upstox call, no download)

| Item | Source | Coverage (counts only, checked before writing this) |
|---|---|---|
| NIFTY 50 index, 1-minute OHLC | `minute_candles`, `NSE_INDEX\|Nifty 50` | 2022-01-03 .. 2026-12-17 |
| India VIX, 1-minute close | `minute_candles`, `NSE_INDEX\|India VIX` | 2022-01-03 .. 2026-12-17 |
| Daily closes (previous close for the gap) | `daily_candles`, through the close-check (`research.audit.daily_close.use_minute_closes`) | 2000 .. 2026-12-17 |
| Weekly expiries | research's `weekly_expiry_rules` (Thursday to Aug 2025, Tuesday from Sep 2025) on the session calendar, plus stored contract expiries | — |

* **No NIFTY futures 1-minute history exists** in the store, so the index is
  used ("futures if present" → not present).
* **The index has no volume** (every 1-minute volume is 0), so a true VWAP
  cannot be computed. The VWAP feature is replaced by a volume-free stand-in,
  `dist_twap` (below), and the report says so.
* **PCR / OI** exist only for 2026-11-16 .. 2026-12-18 (24 days), all inside
  TEST and none in TRAIN or VALIDATION, so no model can learn from them. They
  are excluded from every model; the report states their coverage only.
* Bar times are bar **starts** (09:15 = the bar 09:15:00–09:15:59). "Close at
  time t" = close of the bar that ends at t (starts at t − 1 min).

## 3. Split (by calendar date)

| Set | Dates | Use |
|---|---|---|
| TRAIN | 2022-01-01 .. 2024-12-31 | fit candidates |
| VALIDATION | 2025-01-01 .. 2025-12-31 | choose settings and the best model |
| TEST | 2026-01-01 .. 2026-12-17 (latest in the store) | **once**, at the end |

The final model is refit on TRAIN + VALIDATION (2022–2025) with the settings
chosen on VALIDATION, then predicts TEST once.

## 4. Sessions skipped

1. **Session rule (E1's, with stray bars clipped first):** bars outside
   09:15–15:29 are ignored; the session is skipped unless its first bar is 09:15,
   its last bar is 15:29 and it has at least 370 of 375 one-minute bars.
2. **Close-check:** a session whose Upstox daily close is flagged by the
   close-check is skipped. The session after it is **kept**: its gap uses the
   flagged session's 15:29 one-minute close instead of the flagged daily close
   (owner 2026-12-19, as the rest of research does through `use_minute_closes`).
3. **Data-quality audit (`data-quality`):** that audit checks the bot's
   live-recorded quotes (Nov–Dec 2026), which S9 does not use; it is therefore
   **not** applied (see §12, question 1).

Every skipped session is listed in the report with its reason.

## 5. Decision points and target

* Decision times t = 09:30, 09:45, …, 14:30 (21 per session). The last target
  ends at 15:00, so no window crosses into the next day.
* **y = 1 if close(t + 30 min) > close(t), else 0** (a tie is 0).
* `ret30 = close(t+30) − close(t)` in index points is kept for the cost test.
* A decision point is dropped if close(t), close(t+30) or any feature is
  missing; drop counts are reported per set.

## 6. Features (only bars that close at or before t)

`m` = the bar ending at t; `c`, `o`, `h`, `l` = that day's 1-minute bars.

| Feature | Definition |
|---|---|
| `r5`, `r15`, `r30`, `r60` | ln(c[m] / c[m−k]); if m−k < 0, the day's first open o[0] is used instead |
| `ret_open` | ln(c[m] / o[0]) |
| `gap` | ln(o[0] / previous session's close); a flagged Upstox daily close is replaced by that session's 15:29 one-minute close (`use_minute_closes`) |
| `dist_twap` | ln(c[m] / mean of (h+l+c)/3 over bars 0..m): volume-free stand-in for VWAP distance |
| `ema9_slope`, `ema21_slope` | EMA of 1-minute closes (restarted each day at c[0]); (EMA[m] − EMA[m−5]) / c[m] × 10,000 |
| `atr14` | mean true range of bars m−13..m (true range within the day) / c[m] |
| `rv30` | standard deviation of 1-minute log returns over bars m−29..m (at least 10 returns) |
| `or_width` | (OR high − OR low) / c[m], opening range = bars 09:15..09:29 |
| `or_pos` | (c[m] − OR low) / (OR high − OR low); 0.5 if the range is zero |
| `tod` | minutes from 09:15 to t |
| `dow` | weekday, 0 = Monday |
| `dte` | trading sessions from the day to its weekly expiry (0 on expiry day) |
| `vix` | India VIX at bar m (latest earlier minute of the day; else the previous daily close) |
| `vix_chg` | `vix` − previous session's daily VIX close |

A unit test builds a session, then changes every bar **after** t to random
values and checks that every feature at t is unchanged (no look-ahead).

## 7. Models (no deep learning)

1. **Baselines:** coin flip (p = 0.5) and "always up" (predicts up; its
   probability for log-loss is the up-share of TRAIN + VALIDATION).
2. **Logistic regression:** features standardised on the fitting rows; L2
   penalty, C ∈ {0.01, 0.1, 1, 10}; fitted with scipy L-BFGS (scikit-learn is
   not installed and no new dependency is added).
3. **Gradient boosting:** LightGBM (already a project dependency), small trees:
   (max_depth, num_leaves) ∈ {(2, 4), (3, 8)} × learning_rate ∈ {0.02, 0.05}
   × n_estimators ∈ {100, 300}; min_child_samples 200, subsample 0.8
   (bagging_freq 1), colsample_bytree 0.8, reg_lambda 1, seed 9, one thread,
   deterministic.

**Selection:** every candidate is fitted on TRAIN and scored on VALIDATION by
log-loss. The best setting of each family is kept, and the **best model** is
the family with the lower VALIDATION log-loss. Baselines are not candidates.

**Walk-forward by quarter (stability only, not used for selection):** for each
quarter 2023-Q1 .. 2025-Q4, the chosen setting of each family is fitted on all
earlier data and scored on that quarter (accuracy and log-loss).

## 8. Trading rule for the after-cost test (C)

* At **every** decision point, trade the predicted direction (up if
  p > 0.5, else down): 1 lot (65, as E1) of an approximate long ATM option
  (call for up, put for down), held 30 minutes. Overlapping trades are allowed.
* P&L = **E1's `approx_long_atm` exactly**: gross = 0.5 × points × lot, where
  points = direction × `ret30`; costs = spread + slippage + charges on the
  Black-Scholes ATM premium (India VIX as IV, E1's `Pricer`), with E1's fills:
  the bot's configured charge rates, the backtest cost model's quote (half
  spread 0.25 % of price, at least 1 tick) and the paper broker's slippage
  ticks, tick 0.05.
* Profit factor = sum of winning nets / |sum of losing nets|.

## 9. Pass rule (fixed now; all of A–D on TEST, else FAIL)

| | Condition (best model, 2026 TEST) |
|---|---|
| **A** | Accuracy ≥ 53 % **and** the 95 % block-bootstrap CI lower bound > 50 % (resample TEST sessions with replacement, 10,000 draws, seed 20261219, percentile interval, accuracy = correct / points over the drawn sessions) |
| **B** | Log-loss below **both** baselines (probabilities clipped to [1e-6, 1 − 1e-6]) |
| **C** | Trading rule net P&L after costs > 0 **and** profit factor > 1.1 |
| **D** | Works in at least 3 of the 4 quarters of 2026: a quarter "works" when its accuracy > 50 % **and** its trading-rule net P&L > 0 (Q4 = 1 Oct .. 17 Dec, partial) |

Any of A–D fails → **FAIL**.

## 10. Also reported (never part of the verdict)

* Accuracy by decision time, and by volatility bucket (terciles of `rv30`,
  cut points from TRAIN).
* Feature importance: LightGBM gain; logistic standardised coefficients.
* Accuracy and count where confidence max(p, 1 − p) > 60 %.
* All candidates' VALIDATION scores, the walk-forward table, both baselines'
  TEST scores, and every skipped session.

## 11. Run once

* `python -m research s9` (default) runs TRAIN / VALIDATION / walk-forward only;
  2026 rows are not loaded.
* `python -m research s9 --final` runs the TEST once. It saves the result in the
  research store and refuses to run again if a final S9 result already exists.
  The report records the commit of this file.

## 12. Choices confirmed by the owner (19 Dec 2026, before commit)

1. The data-quality audit is **not** applied (§4.3), because it judges the bot's
   recorded quotes, not the 1-minute history S9 uses.
2. `dist_twap` stands in for VWAP distance (no volume on the index).
3. "Works in a quarter" (D) = accuracy > 50 % **and** net P&L > 0.
4. Trading at every decision point (21 per day, overlapping 30-minute holds).
5. Addition: after a flagged Upstox daily close, the gap is computed from that
   session's 15:29 one-minute close (§4.2, §6); only the flagged session itself
   is skipped.
