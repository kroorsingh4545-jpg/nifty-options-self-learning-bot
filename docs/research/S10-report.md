# S10: five rule changes vs the current rules: report

**No rule passed.** Each rule was tested alone against the current rules, with the pass rule fixed in advance (99 % CI of mean R above 0, or drawdown down 30 % or more with mean R not worse).

Pre-registration: `docs/research/S10-prereg.md`, commit `e1734ac` (first draft `a90e899`), before any S10 result.

## Deviation from the registration's code, found and fixed after the first run

The first run (code `525b98d`) skipped 88 complete sessions (2022-03-24 .. 2022-07-22 with a stray 09:07 bar,
five 2025 sessions with a 15:59 bar, the 2026-12-18 .. 12-23 sessions with a 15:39 bar). Section 3 of the
pre-registration says bars outside 09:15-15:29 are ignored first, as S9 did. This was a code error, not a design
change: it was fixed in `803826f` (with a unit test) and S10 was run again. **Both runs give the same verdicts:
all five judged rules FAIL.** Every number below is from the second run. The first run's `s10_rule_changes` row in
`research.db` is superseded by the second.

## Verdicts

| Rule | Judged on | (a) CI low > 0 | (b) DD -30 %, mean R not worse | Verdict |
|---|---|---|---|---|
| R1 break-even stop at +8 % | history 2022-2025 | no | no | **FAIL** |
| R3 half risk after a winning first trade | history 2022-2025 | no | no | **FAIL** |
| R5a no entries on expiry day (no 0DTE) | history 2022-2025 | no | no | **FAIL** |
| R5b next week's expiry on expiry day | history 2022-2025 | no | no | **FAIL** |
| R2 bot-wide: max 2 entries a day, stop after 2 losses in a row | shadow outcomes | no | no | **FAIL** |
| R4 NIFTY + BANKNIFTY same direction | - | - | - | **SKIPPED** (no BANKNIFTY data) |

## History 2022-2025 (ORB only, ESTIMATED option prices, lot 65, bot sizer Rs 3,000)

| Rule | Trades | Win rate | Mean R (99 % CI) | Total after charges | Max drawdown | vs current rules | Verdict |
|---|---|---|---|---|---|---|---|
| Current rules | 676 | 46.8 % | -0.104 (-0.201 to -0.003) | Rs -155,570 | Rs 165,537 | - | **baseline** |
| R1 break-even stop at +8 % | 685 | 66.6 % | -0.102 (-0.172 to -0.029) | Rs -158,569 | Rs 166,797 | +0.002 R, Rs -2,999 total, +1 % DD | **FAIL** |
| R2 bot-wide: max 2 entries a day, stop after 2 losses in a row | 676 | 46.8 % | -0.104 (-0.201 to -0.003) | Rs -155,570 | Rs 165,537 | +0.000 R, Rs 0 total, +0 % DD | **FAIL** |
| R3 half risk after a winning first trade | 673 | 46.7 % | -0.105 (-0.202 to -0.004) | Rs -154,487 | Rs 164,454 | -0.002 R, Rs 1,083 total, -1 % DD | **FAIL** |
| R3 exact half quantity | 676 | 46.8 % | -0.104 (-0.201 to -0.003) | Rs -153,670 | Rs 163,637 | +0.000 R, Rs 1,900 total, -1 % DD | **info only** |
| R5a no entries on expiry day (no 0DTE) | 639 | 46.3 % | -0.115 (-0.217 to -0.014) | Rs -164,486 | Rs 176,755 | -0.011 R, Rs -8,916 total, +7 % DD | **FAIL** |
| R5b next week's expiry on expiry day | 749 | 47.0 % | -0.098 (-0.187 to -0.006) | Rs -164,901 | Rs 174,209 | +0.006 R, Rs -9,331 total, +5 % DD | **FAIL** |

R2 on history is information only (ORB alone already has at most 2 entries a day); R3 exact half is information only.

## Shadow outcomes (ORB + VWAP + EMA as one bot, real recorded quotes)

111 FILLED shadow trades as candidates, 2026-11-12 .. 2026-12-24, 30 sessions. Only R2 is judged here; the rest is a real-quote check. Most of these dates fall inside S9's TEST period (the data is different: recorded option quotes, not S9's 1-minute index history).

| Rule | Trades | Win rate | Mean R (99 % CI) | Total after charges | Max drawdown | vs current rules | Verdict |
|---|---|---|---|---|---|---|---|
| Current rules | 82 | 58.5 % | +0.052 (-0.261 to +0.368) | Rs 9,589 | Rs 12,750 | - | **baseline** |
| R2 bot-wide: max 2 entries a day, stop after 2 losses in a row | 56 | 58.9 % | +0.054 (-0.265 to +0.362) | Rs 3,534 | Rs 10,256 | +0.003 R, Rs -6,055 total, -20 % DD | **FAIL** |
| R2 cross-day (loss count carries over days) | 56 | 58.9 % | +0.054 (-0.265 to +0.362) | Rs 3,534 | Rs 10,256 | +0.003 R, Rs -6,055 total, -20 % DD | **info only** |
| R1 break-even stop at +8 % | 83 | 36.1 % | -0.044 (-0.274 to +0.202) | Rs -4,451 | Rs 11,857 | -0.095 R, Rs -14,040 total, -7 % DD | **FAIL** |
| R3 half risk after a winning first trade | 77 | 59.7 % | +0.070 (-0.253 to +0.403) | Rs 13,578 | Rs 11,432 | +0.018 R, Rs 3,989 total, -10 % DD | **FAIL** |
| R3 exact half quantity | 82 | 58.5 % | +0.052 (-0.261 to +0.368) | Rs 12,411 | Rs 11,432 | +0.000 R, Rs 2,822 total, -10 % DD | **info only** |
| R5a no entries on expiry day (no 0DTE) | 59 | 54.2 % | -0.042 (-0.346 to +0.271) | Rs -8,723 | Rs 16,829 | -0.094 R, Rs -18,312 total, +32 % DD | **FAIL** |
| R5b next week's expiry on expiry day | 69 | 56.5 % | +0.004 (-0.296 to +0.287) | Rs -2,133 | Rs 12,130 | -0.048 R, Rs -11,722 total, -5 % DD | **FAIL** |

By strategy (shadow):

| Rule | Strategy | Trades | Win rate | Mean R | Total | Max DD |
|---|---|---|---|---|---|---|
| Current rules | orb_options | 22 | 45.5 % | -0.077 | Rs -7,308 | Rs 10,966 |
| Current rules | vwap_ema | 60 | 63.3 % | +0.099 | Rs 16,897 | Rs 8,460 |
| R2 bot-wide: max 2 entries a day, stop after 2 losses in a row | orb_options | 21 | 47.6 % | -0.033 | Rs -5,395 | Rs 9,464 |
| R2 bot-wide: max 2 entries a day, stop after 2 losses in a row | vwap_ema | 35 | 65.7 % | +0.107 | Rs 8,929 | Rs 7,216 |
| R2 cross-day (loss count carries over days) | orb_options | 21 | 47.6 % | -0.033 | Rs -5,395 | Rs 9,464 |
| R2 cross-day (loss count carries over days) | vwap_ema | 35 | 65.7 % | +0.107 | Rs 8,929 | Rs 7,216 |

## Details

* R1 (history): break-even stop armed on 482 trades; it closed 336 of them. Under the current rules those trades had ended: STOP_LOSS 143, TRAILING_STOP 130, SQUARE_OFF 35, TARGET 22, NOT_A_CURRENT_TRADE 6.
* R3 (history): 2 second trades halved; refused for size 0 at the half budget: 3.
* R5a (history): 639 trades (5.5 % fewer than the current rules); mean net per kept trade Rs -257 vs Rs -230.
* R5b (history): 749 trades (-10.8 % fewer than the current rules); mean net per kept trade Rs -220 vs Rs -230.
* R2 (shadow): 34 entries refused by the 2-a-day cap and 0 by the 2-losses stop; trades removed 31.7 %.
* R5b (shadow): {'expiry_day_trades': 23, 'available': 23}

Refusals by rule (history):

* CURRENT: {'COOLDOWN_AFTER_LOSS': 26, 'PREMIUM_BAND': 163, 'SIZE_ZERO': 44}
* R1: {'COOLDOWN_AFTER_LOSS': 17, 'PREMIUM_BAND': 163, 'SIZE_ZERO': 44}
* R2: {'COOLDOWN_AFTER_LOSS': 26, 'PREMIUM_BAND': 163, 'SIZE_ZERO': 44}
* R3: {'COOLDOWN_AFTER_LOSS': 26, 'PREMIUM_BAND': 163, 'SIZE_ZERO': 44, 'SIZE_ZERO_HALF_BUDGET': 3}
* R3_EXACT_HALF: {'COOLDOWN_AFTER_LOSS': 26, 'PREMIUM_BAND': 163, 'SIZE_ZERO': 44}
* R5a: {'COOLDOWN_AFTER_LOSS': 26, 'PREMIUM_BAND': 1, 'R5A_EXPIRY_DAY': 199, 'SIZE_ZERO': 44}
* R5b: {'COOLDOWN_AFTER_LOSS': 31, 'PREMIUM_BAND': 1, 'SIZE_ZERO': 128}

Refusals by rule (shadow):

* CURRENT: {'COOLDOWN_AFTER_LOSS': 3, 'SIZE_ZERO': 25, 'STRATEGY_OPEN_CAP': 1}
* R2: {'COOLDOWN_AFTER_LOSS': 2, 'R2_TWO_ENTRIES_A_DAY': 34, 'SIZE_ZERO': 19}
* R2_CROSS_DAY: {'COOLDOWN_AFTER_LOSS': 2, 'R2_TWO_ENTRIES_A_DAY': 34, 'SIZE_ZERO': 19}
* R3: {'COOLDOWN_AFTER_LOSS': 3, 'SIZE_ZERO': 25, 'SIZE_ZERO_HALF_BUDGET': 5, 'STRATEGY_OPEN_CAP': 1}
* R3_EXACT_HALF: {'COOLDOWN_AFTER_LOSS': 3, 'SIZE_ZERO': 25, 'STRATEGY_OPEN_CAP': 1}
* R1: {'COOLDOWN_AFTER_LOSS': 4, 'SIZE_ZERO': 24}
* R5a: {'COOLDOWN_AFTER_LOSS': 3, 'R5A_EXPIRY_DAY': 23, 'SIZE_ZERO': 25, 'STRATEGY_OPEN_CAP': 1}
* R5b: {'COOLDOWN_AFTER_LOSS': 4, 'SIZE_ZERO': 37, 'STRATEGY_OPEN_CAP': 1}

Exit reasons (history):

* CURRENT: {'STOP_LOSS': 337, 'TRAILING_STOP': 251, 'SQUARE_OFF': 46, 'TARGET': 42}
* R1: {'BREAKEVEN_STOP': 336, 'STOP_LOSS': 196, 'TRAILING_STOP': 122, 'TARGET': 20, 'SQUARE_OFF': 11}
* R2: {'STOP_LOSS': 337, 'TRAILING_STOP': 251, 'SQUARE_OFF': 46, 'TARGET': 42}
* R3: {'STOP_LOSS': 336, 'TRAILING_STOP': 249, 'SQUARE_OFF': 46, 'TARGET': 42}
* R3_EXACT_HALF: {'STOP_LOSS': 337, 'TRAILING_STOP': 251, 'SQUARE_OFF': 46, 'TARGET': 42}
* R5a: {'STOP_LOSS': 320, 'TRAILING_STOP': 236, 'SQUARE_OFF': 46, 'TARGET': 37}
* R5b: {'STOP_LOSS': 359, 'TRAILING_STOP': 270, 'SQUARE_OFF': 76, 'TARGET': 44}

### By year (history)

| Rule | Year | Trades | Win rate | Mean R | Total | Max DD |
|---|---|---|---|---|---|---|
| CURRENT | 2022 | 170 | 48.2 % | -0.087 | Rs -37,757 | Rs 45,543 |
| CURRENT | 2023 | 169 | 39.6 % | -0.221 | Rs -79,948 | Rs 94,464 |
| CURRENT | 2024 | 167 | 53.9 % | -0.009 | Rs 843 | Rs 26,200 |
| CURRENT | 2025 | 170 | 45.3 % | -0.098 | Rs -38,709 | Rs 48,794 |
| R1 | 2022 | 170 | 66.5 % | -0.074 | Rs -27,941 | Rs 32,971 |
| R1 | 2023 | 170 | 62.4 % | -0.187 | Rs -71,682 | Rs 83,171 |
| R1 | 2024 | 170 | 72.9 % | -0.034 | Rs -13,433 | Rs 26,105 |
| R1 | 2025 | 175 | 64.6 % | -0.114 | Rs -45,514 | Rs 51,282 |
| R2 | 2022 | 170 | 48.2 % | -0.087 | Rs -37,757 | Rs 45,543 |
| R2 | 2023 | 169 | 39.6 % | -0.221 | Rs -79,948 | Rs 94,464 |
| R2 | 2024 | 167 | 53.9 % | -0.009 | Rs 843 | Rs 26,200 |
| R2 | 2025 | 170 | 45.3 % | -0.098 | Rs -38,709 | Rs 48,794 |
| R3 | 2022 | 170 | 48.2 % | -0.087 | Rs -36,552 | Rs 45,543 |
| R3 | 2023 | 169 | 39.6 % | -0.221 | Rs -79,948 | Rs 94,464 |
| R3 | 2024 | 165 | 53.9 % | -0.006 | Rs 2,454 | Rs 26,200 |
| R3 | 2025 | 169 | 45.0 % | -0.105 | Rs -40,441 | Rs 48,794 |
| R3_EXACT_HALF | 2022 | 170 | 48.2 % | -0.087 | Rs -36,528 | Rs 45,543 |
| R3_EXACT_HALF | 2023 | 169 | 39.6 % | -0.221 | Rs -79,948 | Rs 94,464 |
| R3_EXACT_HALF | 2024 | 167 | 53.9 % | -0.009 | Rs 2,381 | Rs 26,200 |
| R3_EXACT_HALF | 2025 | 170 | 45.3 % | -0.098 | Rs -39,575 | Rs 48,794 |
| R5a | 2022 | 161 | 47.2 % | -0.116 | Rs -48,099 | Rs 56,657 |
| R5a | 2023 | 168 | 39.3 % | -0.225 | Rs -81,042 | Rs 94,464 |
| R5a | 2024 | 151 | 53.0 % | -0.041 | Rs -11,633 | Rs 25,607 |
| R5a | 2025 | 159 | 46.5 % | -0.068 | Rs -23,712 | Rs 33,726 |
| R5b | 2022 | 185 | 48.6 % | -0.068 | Rs -31,322 | Rs 47,842 |
| R5b | 2023 | 209 | 41.1 % | -0.190 | Rs -86,384 | Rs 100,053 |
| R5b | 2024 | 169 | 51.5 % | -0.054 | Rs -21,376 | Rs 36,965 |
| R5b | 2025 | 186 | 47.9 % | -0.062 | Rs -25,819 | Rs 32,872 |

### After S9: 2026-12-18 onward (information only, few sessions)

| Rule | Trades | Win rate | Mean R (99 % CI) | Total after charges | Max drawdown | vs current rules | Verdict |
|---|---|---|---|---|---|---|---|
| Current rules | 2 | 0.0 % | -1.012 (-1.013 to -1.011) | Rs -4,822 | Rs 4,822 | - | **baseline** |
| R1 break-even stop at +8 % | 2 | 50.0 % | -0.294 (-0.588 to +0.001) | Rs -1,361 | Rs 1,363 | +0.718 R, Rs 3,461 total, -72 % DD | **info only** |
| R3 half risk after a winning first trade | 2 | 0.0 % | -1.012 (-1.013 to -1.011) | Rs -4,822 | Rs 4,822 | +0.000 R, Rs 0 total, +0 % DD | **info only** |
| R5a no entries on expiry day (no 0DTE) | 1 | 0.0 % | -1.011 (-1.011 to -1.011) | Rs -2,477 | Rs 2,477 | +0.001 R, Rs 2,346 total, -49 % DD | **info only** |
| R5b next week's expiry on expiry day | 1 | 0.0 % | -1.011 (-1.011 to -1.011) | Rs -2,477 | Rs 2,477 | +0.001 R, Rs 2,346 total, -49 % DD | **info only** |

## Data

* history_verdict: {'from': '2022-01-03', 'to': '2025-12-31', 'sessions': 986}
* history_after_s9: {'sessions': 2, 'days': ['2026-12-21', '2026-12-22']}
* s9_test_period_not_used: 2026-01-01 .. 2026-12-17 (1-minute history never loaded)
* skipped_sessions: {'2022-10-24': 'first bar 18:15 (not 09:15)', '2023-11-12': 'first bar 18:15 (not 09:15)', '2024-03-02': 'last bar 12:29 (not 15:29)', '2024-05-18': 'last bar 12:29 (not 15:29)', '2024-11-01': 'first bar 18:00 (not 09:15)', '2025-10-21': 'first bar 13:45 (not 09:15)', '2026-12-18': 'close-check: flagged Upstox daily close', '2026-12-23': 'close-check: flagged Upstox daily close'}
* expiry_corrections: ['2025-10-21 -> 2025-10-20']
* stray_bars_ignored: {'sessions': 96, 'bars': 444, 'first': '2022-03-24', 'last': '2026-12-23'}
* shadow: {'candidates': 111, 'first_day': '2026-11-12', 'last_day': '2026-12-24', 'sessions': 30, 'by_strategy': {'vwap_ema': 79, 'orb_options': 32}, 'sim_version': 'd2.1', 'r5b': {'expiry_day_trades': 23, 'available': 23}}
* banknifty_rows: {'minute_candles': 0, 'daily_candles': 0, 'contracts_underlying': 0}
* limits: {'risk_per_trade': 3000.0, 'strategy_daily_loss': 5000.0, 'max_trades_per_day': 4, 'max_open_per_strategy': 2, 'cooldown_minutes': 15, 'max_consecutive_losses': 3, 'global_daily_loss': 10000.0, 'max_open_global': 4, 'capital': 100000.0, 'margin_buffer': 0.02}
* lot_size: 65

## Limits

ESTIMATED option prices on history (flat VIX IV, no skew, no liquidity filter); 1-minute bars (stop checked first); one lot size for every year; the loss limits use realized P&L plus the open trades' initial stop risk (no mark-to-market); the shadow part is small (about 30 sessions) and its R1 / R5b re-simulation ignores bid depth. A PASS only allows a forward shadow log with the owner's approval; nothing goes into the PAPER bot without the owner's approval and `/audit-risk`.

