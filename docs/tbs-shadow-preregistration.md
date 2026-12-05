# TBS shadow simulators S1 and S2: pre-registration (tbs.v1)

Registered: **2026-12-05**, in its own commit, BEFORE either simulator ran on any recorded session.
Design: `research/tbs_shadow/registration.py` `STUDY_TBS` (version `tbs.v1`).
SHA-256 fingerprint: **`06c9798466c5ba93bdec55a103c095cd8f5d663b4a1b90d53c426ec9ee9aa326`**
(`tests/unit/test_tbs_shadow_registered.py` fails if the design changes without a new version).

Owner decision 5 Dec 2026: build S1 and S2 as research SHADOW simulators on recorded quotes only, pre-registered,
Rs 1,000 risk per trade, one trade per strategy per day, never placing orders. They are not bot strategies: nothing
here reaches the PAPER bot, its risk limits or its configuration, and LIVE is never enabled.

## Why recorded quotes only

Study T1 showed the research pricer is far too cheap on expiry day and too dear 2-3 days out. A premium-selling
result from it would be mostly pricer error. These simulators fill every leg at the recorded Upstox bid / ask (plus
the PAPER broker's slippage and the configured charges), so the only model is the cost model.

## The two simulators (hedged versions of the reference ideas)

| | S1 | S2 |
|---|---|---|
| Entry | 09:20 | 13:30 |
| Structure | iron butterfly: short ATM call + put, long wings 1 strike (50 pts) out | two credit spreads as one trade: short call and put at recorded \|delta\| 0.10-0.20 (closest to 0.15), long wings 1 strike further out |
| Per-side stop | short leg mid >= 1.20 x entry mid (reference 20 %) -> close that short + its wing | short leg mid >= 1.50 x entry mid (reference 50-60 %) |
| Position stop | net P&L if closed now <= minus the planned risk -> close all | same |
| Time exit | 15:05 (before the 15:10 square-off) | 15:05 |
| Target | none (NEEDS BACKTEST) | none |
| Wing width | 1 strike (NEEDS BACKTEST) | 1 strike (NEEDS BACKTEST) |

Sizing: risk per lot = both sides stopped (each capped at its spread's max loss) + all charges, as the bot's own risk
per trade (stop distance + slippage + round-trip charges). Lots = min(Rs 1,000 / risk per lot, Rs 5,000 / max loss at
expiry per lot, 10). Zero lots is NO_TRADE_RISK; every session with data also gets a descriptive 1-lot outcome,
labelled UNSIZED_1_LOT and never counted as a result. Monitoring every 60 s on the archived 5-second quotes.

## What it can and cannot say

No verdict: shadow evidence only. An evaluation needs its own pre-registration once a strategy has 40 sessions with
data. Known limits: about 16 sessions at first (VIX 15-18, 3 expiry days); the recorded band was ATM +/-5 strikes
until 5 Dec, so S2's far strikes and wings are often unrecorded (NO_DATA) until the wider recording runs; stops fill
at the next 60-second check; no legging risk is modelled.
