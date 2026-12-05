# TBS shadow S1 / S2: pre-registration tbs.v3 (S1b's stop on price only)

Registered: **2026-12-05**, in its own commit, BEFORE any v3 run and before the first judged session (7 Dec 2026).
Design: `research/tbs_shadow/registration_v3.py` `STUDY_TBS_V3` (version `tbs.v3`).
SHA-256 fingerprint: **`71652ff22af14bd203f204ae2300e905c5a54c4051534061775e2c803ee6983d`**
(`tests/unit/test_tbs_shadow_v3_registered.py` fails if the design changes without a new version).

Owner decision 5 Dec 2026. tbs.v3 = tbs.v2 with **one change**, the S1b stop. tbs.v1 and tbs.v2 stay registered and
unchanged. Shadow only: never an order, S1 / S2 are not bot strategies, LIVE off.

## The change

In tbs.v2, S1b closed when "net P&L if closed now <= -R", which counts the round-trip cost of four legs (about one R
for a 50-point iron butterfly), so it fired within minutes on costs (`docs/tbs-shadow-v2-findings.md`).

In tbs.v3, S1b closes everything at the first monitoring time the **price loss** reaches the structure's max loss, both
on **mid prices**: price loss = (entry mids of the shorts - their current mids + current mids of the wings - their
entry mids) x lot (all four legs need a usable mid that minute); threshold = the max loss at expiry from the entry mids
x lot. No spread, slippage or charge is in the stop. The exit is then filled at the recorded bid / ask + slippage and
all charges are added to the result. R is unchanged from tbs.v2.

## Unchanged from tbs.v2

S1a, S2a_CALL, S2a_PUT, S2b; 1 lot; recorded bid / ask fills; R; judgement only from **7 Dec 2026**, mean R, day-block
bootstrap, 99 % interval (Bonferroni over 5 variants), 40 sessions minimum.
