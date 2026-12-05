# TBS shadow S1 / S2, judged per 1 lot: pre-registration (tbs.v2)

Registered: **2026-12-05**, in its own commit, BEFORE any v2 variant ran.
Design: `research/tbs_shadow/registration_v2.py` `STUDY_TBS_V2` (version `tbs.v2`).
SHA-256 fingerprint: **`5ffa39a4de31e2c4176b51df9e0df0e6d6dc74ea3e4f8462fab85912d1f7b2be`**
(`tests/unit/test_tbs_shadow_v2_registered.py` fails if the design changes without a new version).
tbs.v1 stays registered and unchanged.

Owner decision 5 Dec 2026: judge S1 and S2 per 1 lot in rupees and R, without the Rs 1,000 budget gate. Sizing is
decided later from the Monte Carlo study (T2). Shadow only: never an order, S1 / S2 are not bot strategies, LIVE off.

## Variants (everything else as tbs.v1: recorded bid / ask fills, nearest expiry, 60-s monitoring, 15:05 exit)

| Variant | Structure | Stops | R (per trade, from its own entry) |
|---|---|---|---|
| S1a | 09:20 iron butterfly, 50-pt wings | each side at short mid >= 1.20 x entry; position stop at -R | both sides stopped (each capped at its spread's max loss) + all charges |
| S1b | same | no per-side stop; ONE position stop at -R | the structure's max loss at expiry + all charges |
| S2a_CALL | 13:30 call credit spread only (\|delta\| 0.10-0.20, 50-pt wing) | 50 % stop; position stop at -R | that side stopped (capped) + charges |
| S2a_PUT | 13:30 put credit spread only | same | same |
| S2b | both spreads as one trade | each side's 50 % stop; position stop at -R | both sides stopped (capped) + charges |

"One side only" is reported as both a call-only and a put-only variant rather than picking one, so no side is chosen
after seeing data.

## Judgement

* **Only sessions from 7 Dec 2026** count: 16 Nov - 4 Dec were already seen in the v1 run and are shown as SEEN.
* Per variant: mean R with a day-block bootstrap (10,000 draws, seed 20261209), **99 % interval** (Bonferroni over 5
  variants). PASS = entirely above 0, FAIL = entirely below 0, UNCLEAR otherwise, INSUFFICIENT under **40 judged
  sessions** (about February 2027 for S1; S2 needs recorded far strikes every day).
* A PASS allows only a sizing study from T2 and, with owner approval, a PAPER design with its own pre-registration
  and /audit-risk. It never enables anything by itself.
