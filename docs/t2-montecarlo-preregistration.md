# Study T2: Monte Carlo drawdowns of defined-risk premium selling: pre-registration (t2.v1)

Registered: **2026-12-05**, in its own commit, BEFORE any simulation was run.
Design: `research/montecarlo/registration.py` `STUDY_T2` (version `t2.v1`).
SHA-256 fingerprint: **`deccdf16ddfef384731225c027566827e5bd398279a52094251b9eda756fb6a2`**
(`tests/unit/test_montecarlo_registered.py` fails if the design changes without a new version).

Owner decision 5 Dec 2026 (TBS Phase 2, group A, item 8). Research only: synthetic draws, no market data, no Upstox
call, no change to the PAPER bot, its strategies, risk limits, configuration or existing tests. LIVE is never enabled.
**It informs a later sizing decision only; it never changes a size or a limit.**

## The question

Two hedged premium-selling strategies (S1-like at 09:20, S2-like at 13:30), Rs 1,00,000 each, under our Rs 5,000
strategy and Rs 10,000 global daily caps and a fixed rupee risk per trade: how deep and how long are one-year
drawdowns, and which risk per trade keeps them tolerable? It says nothing about whether such a strategy makes money.

## Assumed loss shapes (not estimates)

Outcomes per trade in R = the position's max loss at entry (after costs). Win size solved so the mean equals the
target expectancy (-0.05 R, 0, +0.05 R):

| Shape | Win prob | Full max loss | Partial loss | Win size at E = 0 |
|---|---|---|---|---|
| CREDIT_SPREAD_HELD | 0.70 | 0.10 at -1 R | 0.20 at -0.50 R | +0.29 R |
| IRON_FLY_LEG_STOPS | 0.45 | 0.03 at -1 R | 0.52 at -0.35 R | +0.47 R |
| FAR_OTM_WIDE_STOP | 0.85 | 0.04 at -1 R | 0.11 at -0.60 R | +0.13 R |

## Simulation

* Risk per trade Rs 1,000 / 1,500 / 2,000 / 3,000; max loss per lot Rs 1,000 / 2,000 / 3,000.
* The guard replayed per trade: budget = min(risk per trade, remaining strategy cap, remaining global cap); lots =
  floor(budget / max loss per lot); no lot means no trade. Pause after 3 losses in a row; stop at the caps; S1 trades
  before S2; trades are sequential.
* Regimes: **BASE** (1 trade per strategy per day, independent), **SAME_DAY** (1 trade, both strategies lose on the
  same days), **STRESS** (4 trades per day, same days, max loss 1.25 R for legging / latency failures).
* 10,000 paths x 250 days, numpy `default_rng(20261208)`, the same seed for every scenario.

## Outputs and criteria

* Per strategy and combined: max drawdown (Rs and % of capital; median and 95th percentile), longest drawdown in
  trading days (median, 95th), share of days at a cap, days above a cap, final P&L (median, 5th percentile).
* **ACCEPTABLE** risk per trade (expectancy 0): P(one-year max drawdown > 20 % of strategy capital) <= 5 % AND the
  median longest drawdown <= 60 trading days. Reported: the largest acceptable risk per trade per (shape, max loss per
  lot, regime).
* **Rs 3,000 FITS the caps** when no simulated day loses more than Rs 5,000 for a strategy or Rs 10,000 overall
  (only the 1.25 R tail of STRESS can break this).

## Limits

The shapes are assumptions; days are independent (no volatility clustering); R includes costs by assumption; no
intraday open-trade interplay; lot granularity only through max loss per lot.
