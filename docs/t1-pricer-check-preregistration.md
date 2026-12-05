# Study T1: research option pricer vs recorded quotes: pre-registration (t1.v1)

Registered: **2026-12-05**, in its own commit, BEFORE the pricer was compared with any recorded quote.
Design: `research/pricer_check/registration.py` `STUDY_T1` (version `t1.v1`).
SHA-256 fingerprint: **`f5bffeb4a0db090539535e53c217345a6fad3e69f5af51a1d22658a93eced079`**
(`tests/unit/test_pricer_check_registered.py` fails if the design changes without a new version).

Owner decision 5 Dec 2026 (TBS Phase 2, group A, item 4). Research only: stored data, no Upstox call, no change to
the PAPER bot, its strategies, risk limits, configuration or existing tests. LIVE is never enabled.

## Why

Every option result in E1, S1, S7 and S8 is ESTIMATED with one pricer: Black-Scholes, India VIX as a flat IV, D3
business-time clock. D3 found VIX about 1.7x too high against realised intraday variance. For option BUYING that bias
mostly cancels (bought and sold at the same model). For premium SELLING it is the whole result: a pricer that charges
too much for options makes a short straddle or credit spread look profitable. Before any hedged S1 / S2 history study,
we check the pricer against the market.

## What was already seen

D3's VIX-vs-realised ratio; the pricer's documented weaknesses; the lowest recorded Upstox |delta| per day (Phase-1
audit). **Not seen: any model price next to a recorded option price.**

## Samples

* Sessions 2026-11-12 .. 2026-12-04 with archived option quotes (`archive-quotes` first). Sessions without an archived
  NIFTY index or VIX quote give no samples (12 and 13 Nov have none: market quotes were recorded from 16 Nov).
* Checkpoints 09:20, 09:30, 10:00, 11:00, 12:00, 12:30, 13:30, 14:00, 14:30, 15:00.
* Spot: last archived NIFTY quote at or before the checkpoint (at most 60 s old); VIX: same (at most 120 s).
* Option: every recorded contract (current and next weekly expiry) with a quote at most 10 s old, bid > 0,
  ask >= bid, mid >= Rs 1, spread at most 20 % of the mid.
* Model: the E1 `Pricer`, composed exactly as `orb-study` does, with the contract's own expiry.

## Buckets, metric, verdicts

* DTE (trading sessions to expiry): 0, 1, 2, 3, 4+. Moneyness: ATM (strike nearest spot, per type), CALL/PUT 0.20-0.30
  and 0.10-0.20 by the recorded Upstox |delta|.
* **Bias = median log(model / mid)** per bucket; day-block bootstrap 95 % interval (10,000 draws, seed 20261207).
  Also the median rupee error per lot (65) and the median IV scale k (the factor on VIX that reproduces the mid).
* Bucket: **INSUFFICIENT** (< 5 sessions or < 30 samples), **OK** (interval inside +/-0.10), **MATERIAL** (interval
  entirely beyond +/-0.10), **UNCLEAR** otherwise.
* Overall, from the 10 key buckets (DTE 0 and 1 x 5 moneyness): **RELIABLE_0_1_DTE** (all OK),
  **UNRELIABLE_0_1_DTE** (any MATERIAL), **UNDETERMINED** otherwise.
* Candidate correction: k per (moneyness, DTE 0 / 1 / 2+) fitted on sessions up to 2026-11-24, tested once on later
  sessions; it **holds** when the corrected bias's interval is inside +/-0.10. Descriptive only; never applied to an
  earlier study.

Known before running (from the calendar, not from results): the window holds only 3 expiry days (17 Nov, 23 Nov
moved from the 24 Nov holiday, 1 Dec) and 3 one-day-before sessions, so the 0 and 1 DTE buckets will most likely be
INSUFFICIENT on the first run. The design stays t1.v1; the study is re-run as sessions accumulate (5 expiry days by
about 15 Dec).

## Consequence and limits

UNRELIABLE and the correction does not hold: 0-1 DTE premium-selling history estimates from this pricer are not
usable; forward recorded quotes only. UNRELIABLE and it holds: a later study may use the corrected pricer with its own
registration. Limits: about three weeks of quotes, all at VIX 15-18; 5-second sampled quotes, mid is not a fill; far
wings are rarely recorded (ATM +/-5 current, +/-3 next expiry); the Upstox delta is the broker's own model (buckets
only).
