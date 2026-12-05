# TBS shadow simulators S1 / S2: first run (tbs.v1)

Design: `docs/tbs-shadow-preregistration.md` (fingerprint `06c97984...a326`, committed alone before this run).
Run 2026-12-05 with `python -m research tbs-shadow` on the 14 archived sessions 16 Nov - 4 Dec (12-13 Nov have no
archived NIFTY quotes). JSON stored as `tbs_shadow`. **Shadow only: no order, no verdict; every summary is
INSUFFICIENT until a strategy has 40 sessions with data.** Fills are the recorded bid / ask plus slippage and charges;
no option model is used.

## S1: 09:20 iron butterfly (50-point wings, 20 % per-side stops)

* **It never trades at Rs 1,000 per trade.** All 11 sessions with data are NO_TRADE_RISK: risk per lot is Rs 1,930
  - 3,820 (median Rs 3,714). The worst case at expiry is small (median Rs 502 per lot), but the registered risk
  counts both sides stopping on one day. With ATM premiums of 60-170 points a 20 % stop is 12-34 points per side,
  mostly capped by the 50-point spread, x 65 units.
* **The 20 % per-side stop fired on every session (11 of 11)**, often on both sides (17 Nov: put 09:34, call 10:18).
* Descriptive 1 lot (UNSIZED, not a result): total -Rs 4,469 over 11 sessions, mean -Rs 406, median -Rs 859, 3 wins.
  By DTE: 0 DTE (2 sessions) mean -Rs 1,076; 1 DTE (3) +Rs 124; 2-4 DTE (6) -Rs 150 to -Rs 714.
* 3 sessions NO_DATA: the bot started recording at 10:11-10:35, after the 09:20 entry.

## S2: 13:30 far-OTM credit spreads (|delta| 0.10-0.20, 50-point wings, 50 % stops)

* **Data is the limit.** Only the 3 expiry days had recorded strikes in the 0.10-0.20 delta range with their wings
  (the recorded band was ATM +/-5 strikes). 9 sessions had no call in range and 2 had no recorded wing. Wing recording
  (ATM +/-12 nearest, +/-10 next expiry) starts with the next session.
* The 3 trades were 1 lot each (risk per lot Rs 790-930, worst case Rs 2,900 at expiry). **All 3 hit a 50 % side stop
  and lost:** -Rs 39, -Rs 447, -Rs 407 (total -Rs 894). The credits were small (7-9 points per unit for both spreads
  together), so charges and the recorded spreads take a large share.

## What it means (informs only)

* As registered, S1 cannot be tested at Rs 1,000: it needs either a larger budget or a different stop rule. Either
  one is a **new version (tbs.v2) with its own pre-registration**, the owner's choice. Nothing was changed here.
* S2 needs the wider recording; re-run `archive-quotes` then `tbs-shadow` after each session.
* 14 sessions at India VIX 15-18 say nothing about edge. The per-session rows are the useful part: they show how
  often 20 % and 50 % stops fire on real quotes.

## Limits

60-second monitoring on 5-second quotes (a live stop fills sooner); fills at the recorded bid / ask assume the size is
there; all legs filled at one quote time (no legging); 3 expiry days; S2 sample restricted to expiry days by the old
recording band.
