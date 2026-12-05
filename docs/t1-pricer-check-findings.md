# Study T1: research option pricer vs recorded quotes: findings (t1.v1)

Design: `docs/t1-pricer-check-preregistration.md` (fingerprint `f5bffeb4...d079`), run 2026-12-05 with
`python -m research pricer-check` after `archive-quotes` for 2-4 Dec (JSON stored as `t1_pricer_check`).
4,593 samples, 14 sessions (16 Nov - 4 Dec; 12 and 13 Nov have no archived NIFTY / VIX quotes, as expected).
Skipped: 11 checkpoints without a fresh NIFTY / VIX quote, 23 option quotes by the quote filter.

## Registered verdict: UNDETERMINED

All ten 0-1 DTE key buckets are **INSUFFICIENT** (3 sessions each; 5 needed), as the registration expected. The only
bucket with enough data is 4+ DTE ATM: **OK** (bias +0.06, interval +0.04 to +0.09). Re-run after more expiry days
(5 expiry days by about 15 Dec); the design stays t1.v1.

## What the numbers already show (descriptive, not a verdict)

bias = median log(model / mid): **negative = the pricer is too CHEAP**, positive = too dear. k = the factor on VIX
that would reproduce the market mid.

| DTE | ATM | 0.20-0.30 delta wings | 0.10-0.20 delta wings | k (ATM) |
|---|---|---|---|---|
| 0 (expiry day, 3 sessions) | **-0.53** (model ~59 % of mid, Rs -1,330 / lot) | -1.4 to -1.9 | -2.2 to -3.1 (model 5-11 % of mid) | **1.72** |
| 1 (3 sessions) | -0.05 | -0.19 | -0.41 to -0.49 | 1.05 |
| 2 (3 sessions) | **+0.16** (Rs +1,810 / lot) | +0.31 to +0.37 | (too few) | 0.84 |
| 3 (3 sessions) | +0.10 | +0.20 | (none recorded) | 0.91 |
| 4+ (14 sessions) | +0.06 (OK) | +0.04 (2 sessions) | (none recorded) | 0.94 |

1. **The error changes sign with days to expiry.** Two to three days out the pricer charges 10-40 % too much (VIX is
   above the weekly options' own IV, consistent with D3's "VIX too high"). On expiry day it charges far too little:
   the market prices 0-DTE options at about **1.7x VIX**, and far wings at many times the model price.
2. **Skew is real on expiry day:** put wings are priced closer to the model than call wings (put minus call bias
   +0.50 at 0.20-0.30 delta, +0.95 at 0.10-0.20); from 1 DTE on the difference is near zero.
3. **Morning vs afternoon (0-1 DTE pooled, 4-6 sessions):** ATM -0.25 morning, -0.33 afternoon; 0.10-0.20 call wings
   -1.7 morning, -3.0 afternoon. Far OTM afternoon options (the S2 idea) are the worst-modelled options of all.
4. **The candidate correction cannot be judged yet:** only one 0-DTE and one 1-DTE session falls after the fit
   cut-off. For 2+ DTE ATM it HOLDS (k 0.89; test bias -0.07, interval -0.09 to -0.05, 8 sessions); for 2+ DTE put
   wings UNCLEAR.

## Consequence (as registered, plus what the descriptive table implies)

* Registered: UNDETERMINED, so nothing is concluded for 0-1 DTE yet.
* Practical: **no 0-DTE premium-selling history study should use this pricer** until T1 has 5+ expiry days. Its
  expiry-day prices are 40-95 % too low, so the credit received, the per-leg 20 % stop levels and the wing costs
  would all be wrong. On 2-3 DTE the pricer flatters selling (it overprices what you sell).
* E1, S1, S7, S8 (long ATM options) are less exposed: buying and selling at the same model largely cancels the level
  error, but their expiry-day results (the least reliable, as their findings already said) are confirmed to be badly
  priced.

## Limits

Three weeks, VIX 15-18 only; 3 expiry days; 5-second sampled quotes (mid is not a fill); far wings are rarely
recorded (no 0.10-0.20 delta calls beyond 1 DTE); the Upstox delta used for buckets is the broker's own model.
