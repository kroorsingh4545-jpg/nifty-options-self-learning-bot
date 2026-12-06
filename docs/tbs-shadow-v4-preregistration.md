# TBS shadow S1 / S2: pre-registration tbs.v4 (adds S1c, wings at 0.15 delta)

Registered: **2026-12-06**, in its own commit, BEFORE any v4 run (S1c has never been simulated) and before the first
judged session (7 Dec 2026).
Design: `research/tbs_shadow/registration_v4.py` `STUDY_TBS_V4` (version `tbs.v4`).
SHA-256 fingerprint: **`9091961c392b7e39f0baf4141e457a13b0c3f91292261de7f6a56fcea3673f13`**
(`tests/unit/test_tbs_shadow_v4_registered.py` fails if the design changes without a new version).

Owner decision 6 Dec 2026. tbs.v4 = tbs.v3 plus **one new variant, S1c**. tbs.v1, tbs.v2 and tbs.v3 stay registered and
unchanged. Shadow only: never an order, S1 / S2 are not bot strategies, LIVE off.

## Why

tbs.v3's S1b (50-point iron butterfly, stop on the price loss at the max loss) still stopped on 8 of 11 seen days on
ordinary moves: the 2-strike wings make the max loss tiny. S1c keeps everything about S1b except where the wings sit.

## The new variant S1c

- **Entry and shorts:** S1's 09:20 iron butterfly, the same ATM short call and short put (strike nearest the spot
  among strikes with both a call and a put quoted).
- **Wings:** each protective wing at the recorded strike nearest **0.15 |delta|** at entry, from the recorded Greeks:
  the call wing among recorded calls above the ATM strike, the put wing among recorded puts below it, each with a
  fresh quote at entry (at most 10 s old, usable mid) that carries a recorded delta. Tie: the further OTM strike.
- **Not in the band:** the 0.15-delta strike counts as inside the recorded band only if that side's recorded deltas
  bracket it (at least one |delta| >= 0.15 and one <= 0.15). Otherwise the session is NO_DATA for S1c, logged
  **"no data"**.
- **Stop:** tbs.v3's S1b stop. No per-side stop; everything closes at the first monitoring time the **price loss**
  on mids reaches the structure's max loss at expiry from the entry mids x lot. Spreads, slippage and charges are not
  in the stop; they are added to the result afterwards.
- **R:** as S1b, the max loss at expiry from the filled entry + round-trip charges. 1 lot, recorded bid / ask fills.

## Unchanged from tbs.v3

S1a, S1b (price stop), S2a_CALL, S2a_PUT, S2b; 1 lot; recorded bid / ask fills; R; judgement only from **7 Dec 2026**,
mean R, day-block bootstrap (10,000 draws, seed 20261209), 40 sessions minimum. The Bonferroni rule is the same and
now counts six variants: a **99.17 %** interval (0.05 / 6 two-sided) instead of 99 % (0.05 / 5).
