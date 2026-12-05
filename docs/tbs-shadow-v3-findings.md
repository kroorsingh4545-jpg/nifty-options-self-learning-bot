# TBS shadow tbs.v3: first run (descriptive, SEEN sessions only)

Run 2026-12-05 after the design was committed (1eedc67). Every archived session (16 Nov - 4 Dec) is before the first
judged session (7 Dec), so nothing here is evidence for or against S1b; all five variants are INSUFFICIENT.

S1a, S2a_CALL, S2a_PUT and S2b are identical to tbs.v2 (test `test_every_other_variant_is_exactly_tbs_v2`).

S1b (stop on the mid-price loss only), 1 lot, 11 traded sessions:

| | tbs.v2 (stop with costs) | tbs.v3 (stop on price) |
|---|---|---|
| position stops | 9 of 11 | 8 of 11 |
| stop times | 09:21 - 10:54, most within 10 minutes | 09:23 - 12:10, later on 5 days |
| total | Rs -5,283 | Rs -5,476 |
| mean R | -0.955 | -0.991 |

The cost-driven stop is gone (a test pins it: wider spreads with flat mids no longer stop v3). What remains is a
property of the registered structure, not of the stop: with wings one strike (50 points) away, the iron fly's max loss
from the entry mids is only a few points per unit (median R about Rs 500 a lot), so an ordinary NIFTY move towards a
wing reaches it, on 26 and 27 Nov within 3 minutes. Each stopped trade then pays the exit spreads and charges on top,
so a stopped S1b loses a little more than 1 R. Any change (wider wings, another stop) would be a new version, the
owner's choice; the judgement from 7 Dec runs as registered.
