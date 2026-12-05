# TBS shadow tbs.v2 (1 lot, rupees and R): first run

Design: `docs/tbs-shadow-v2-preregistration.md` (fingerprint `5ffa39a4...b2be`, committed alone before this run).
Run 2026-12-05 with `python -m research tbs-shadow` (report `tbs_shadow_v2`; `--v1` reproduces tbs.v1).
**Every variant is INSUFFICIENT: 0 judged sessions.** The judgement starts with the session of 7 Dec 2026; the 14
sessions below were already seen in the v1 run and are SEEN only. Shadow only: no order, nothing sized.

## SEEN sessions (16 Nov - 4 Dec), 1 lot

| Variant | Traded | Total Rs | Mean Rs | Mean R | Wins | Median R (Rs) | Exits |
|---|---|---|---|---|---|---|---|
| S1a (20 % per side) | 11 | -4,469 | -406 | -0.15 | 3 | 3,714 | side stop 11 |
| S1b (one stop at max loss) | 11 | -5,283 | -480 | -0.95 | 1 | 502 | position stop 9, time 2 |
| S2a_CALL | 3 | -370 | -123 | -0.33 | 1 | 421 | side stop 1, time 2 |
| S2a_PUT | 3 | -524 | -175 | -0.43 | 1 | 442 | side stop 2, time 1 |
| S2b (both sides) | 3 | -894 | -298 | -0.34 | 0 | 812 | side stop 3 |

S1a reproduces the v1 descriptive 1-lot run exactly (same simulator, same fills), as it should.

## A design problem found: S1b's stop fires on costs

S1b's R is the iron butterfly's max loss at expiry plus charges: about Rs 500 per lot, because 50-point wings around a
~46-point credit leave only ~4 points at risk. Its registered stop ("net P&L if closed now <= -R") counts the cost of
closing four legs: crossing four spreads plus Rs 250-320 of charges, which is already about one R. **It fired 1-20
minutes after entry on 9 of 11 sessions** (09:21-09:35 on 8 of them), on costs rather than a market move. As
registered, S1b measures the round-trip cost of a 50-point fly, not the strategy. Fixing it (for example a stop on
the mid-price loss only, or wider wings) is a new version, **tbs.v3, the owner's choice**. tbs.v2 stays as
registered and keeps running.

## Other observations (SEEN, descriptive)

* The 20 % per-side stop (S1a) fired on every session; R for S1a is about Rs 3,700 per lot, so a typical loss is
  0.1-0.5 R.
* S2 had recorded far strikes only on the 3 expiry days. From 7 Dec the recording reaches ATM +/-12 strikes, so S2
  should have data most days.
* Charges per 1-lot trade: Rs 210-330 for the 4-leg structures, a large share of a 7-9 point S2 credit.

## What happens next

`daily-research.bat` now runs `tbs-shadow` every evening after `archive-quotes` (step 5 of 11). The judgement
needs 40 sessions from 7 Dec (about February 2027).
