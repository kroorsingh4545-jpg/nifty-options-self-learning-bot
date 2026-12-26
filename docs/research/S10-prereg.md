# S10: five rule changes vs the current rules: pre-registration (s10.v1)

Registered: **2026-12-26**, on branch `research/s10`, BEFORE any S10 number was computed. First draft `a90e899`; this
version adds the owner's choices of 26 Dec 2026 (section 11), still before any S10 run.
Owner task S10 (26 Dec 2026). Research only: stored data in `data/research.db`, no Upstox call, no change to the PAPER
bot, its strategies, risk limits, configuration or existing tests. LIVE is never enabled. `.env` is not read.

Anything decided after the first S10 result is labelled POST-HOC and never changes the verdict. A change to this design
needs a new version (s10.v2) and a new registration.

## 1. The question

Each of five rule changes is tested **on its own** against the current rules: does it make the trades better?
Combinations are not tested (any combination would be POST-HOC).

## 2. What was already seen

* E1, S7, S8: on 2022-2026 history the bot's ORB entries with the bot's premium exit lose money in every year
  (ESTIMATED option prices). S1: the VWAP direction is a coin flip.
* S9: the 2026-01-01 .. 2026-12-17 NIFTY 1-minute history was used once as S9's TEST. **S10 does not use that
  history at all.**
* Shadow outcomes (counts and totals only, checked while writing this): 111 FILLED counterfactual trades, 32 ORB
  (net Rs -15,576) and 79 VWAP + EMA (net Rs -24,211), 2026-11-12 .. 2026-12-24.
* **Not seen:** any result of R1-R5 in any period.

## 3. Data (counts checked before writing this file; read-only)

| Item | Source | Coverage |
|---|---|---|
| NIFTY 50 index, 1-minute OHLC | `minute_candles`, `NSE_INDEX\|Nifty 50` | 2022-01-03 .. 2026-12-23 |
| India VIX, 1-minute close (IV for the ESTIMATED prices) | `minute_candles`, `NSE_INDEX\|India VIX` | 2022-01-03 .. 2026-12-23 |
| Daily closes (through the close check, `use_minute_closes`) | `daily_candles` | 2000 .. 2026-12-23 |
| Weekly expiries | stored contract expiries where present, else research's weekly expiry rules on the session calendar (as E1) | |
| Shadow outcomes, real recorded option quotes | `shadow_outcomes` (sim `d2.1`, FILLED) + `quote_archive` / `quote_minute_bars` | 2026-11-12 .. 2026-12-24 |
| BANKNIFTY (index, options, any interval) | none: not in `minute_candles`, `daily_candles` or `contracts` | **no data** |

How each part is used:

| Part | Dates | Use |
|---|---|---|
| **HISTORY VERDICT** | 2022-01-03 .. 2025-12-31 (1-minute history, ORB) | PASS / FAIL for **R1, R3, R5a, R5b** |
| **SHADOW VERDICT** | shadow outcomes, 2026-11-12 .. 2026-12-24 (ORB + VWAP + EMA, real quotes) | PASS / FAIL for **R2** only; for R1, R3, R5a, R5b a real-quote check, information only |
| 2026 S9 TEST period of the 1-minute history | 2026-01-01 .. 2026-12-17 | **not used** (owner, 26 Dec 2026) |
| After S9 | 2026-12-18 .. 2026-12-23 (4 sessions of 1-minute history) | information only (too few days) |

The shadow outcomes are recorded option quotes, not S9's data, but most of their dates (2026-11-12 .. 2026-12-17)
fall inside S9's TEST period; the owner chose to keep them (26 Dec 2026) and the report says so.

Session rule for the history (E1's): bars outside 09:15-15:29 ignored; a session is used only if its first bar is
09:15, its last bar 15:29 and it has at least 370 of 375 bars; a session whose daily close the close check flags is
skipped. Every skipped session is listed in the report.

## 4. Current rules (the baseline)

### 4.1 On history (ORB only)

VWAP + EMA needs futures volume and there is no futures 1-minute history in the store, so on history only ORB is
replayed.

* **Entries:** the bot's ORB signals from `research.regime.orb.orb_signals` (the replica parity-tested against the
  bot's strategy): opening range 09:15-09:30, 5-minute close beyond the range by 5 points, entries 09:30-11:00, at
  most 1 entry per direction per day, range at least 10 points and at most 1.5 %.
* **Option:** long ATM weekly (call for up, put for down), nearest expiry on or after the day (0DTE on expiry day).
  **ESTIMATED** price, exactly E1's `Pricer`: Black-Scholes, India VIX as a flat IV, D3 business-time clock, r 0.065.
  Premium band 40-400 on the estimated premium. Liquidity filters (volume, OI, spread) cannot be applied on history.
* **Fills and costs:** E1's `Fills`: the bot's configured charge rates, the backtest cost model's quote (half spread
  0.25 % of price, at least 1 tick), the paper broker's 1 slippage tick, tick 0.05. Every rupee figure is after all
  of these.
* **Exit:** `research.orb_study.options.our_exit_long`: stop 25 % below the entry, target 2 R, trailing stop in R
  (activates at +1 R, trails 0.5 R behind the peak), square-off at 15:10. Each 1-minute bar: stop on the adverse
  extreme, then target on the favourable extreme, then the trail moves (effective next bar); a level the bar opened
  through fills at the open.
* **Size:** the bot's sizer `risk.position_sizer.size_position`: risk budget Rs 3,000 (PAPER value), but never more
  than the day's remaining loss room; lots = floor(budget / ((entry - stop + exit slippage) x lot)), charges counted
  inside the budget, capital Rs 100,000 per strategy. **0 lots = no trade** (as the bot refuses it). Lot size **65**
  in every year (today's lot, as E1 and S9).
* **Day rules (the bot's `DailyLossGuard`, applied in time order):** per strategy at most 4 trades a day, at most 2
  open, 15-minute cool-down after a losing exit, pause for the day after 3 losses in a row, daily loss limit
  Rs 5,000; global daily loss limit Rs 10,000 and at most 4 open. The consecutive-loss count resets every day and is
  kept per strategy, as in the bot.

### 4.2 On the shadow outcomes (ORB + VWAP + EMA)

* Every FILLED `d2.1` shadow trade is a candidate: its signal time, entry and exit times and prices, and exit reason
  come from the shadow harness (real recorded quotes, the bot's exit rules).
* The day rules of 4.1 (per strategy and global) are applied in time order to decide which candidates are taken; the
  harness itself judges every signal alone.
* Size: re-sized with the bot's sizer (as in 4.1, with the harness's entry and initial stop), lot 65; P&L per unit
  from the shadow trade's entry and exit prices; charges recomputed for the new quantity with the bot's charge model.

## 5. The rules tested (each alone; everything else stays as in section 4)

* **R1, break-even stop.** When the option's price reaches **entry price x 1.08** (entry price = the fill paid), the
  stop moves up to the **break-even price**: the lowest tick price at which closing the trade, after the model's exit
  spread, slippage and both orders' charges, gives net >= Rs 0. Checked on each bar's favourable extreme; the new stop
  applies from the next bar (as the trail does). The stop only moves up: stop = max(current stop, break-even). A bar
  that opens below the break-even stop fills at its open, so a small loss is still possible. On the shadow outcomes
  the trade is re-simulated on its recorded quotes with the same rule.
* **R2, the whole bot as one: at most 2 entries a day, and stop for the day after 2 losses in a row.** Counted over
  ORB and VWAP + EMA together, in time order: a third entry of either strategy on the same day is refused, and after
  two losing exits in a row (by exit time, either strategy) no new entry of either strategy is taken for the rest of
  the day. The count resets at the start of each day. Judged on the **shadow outcomes** (section 3), the only data
  with both strategies.
  Also reported, information only, not judged:
  * **R2 cross-day:** the same, but the losses-in-a-row count does not reset at the start of a day; when it reaches
    2, no new entry for the rest of that day, and the count then goes back to 0.
  * **R2 on history (ORB only):** expected NO EFFECT, since ORB alone already has at most 2 entries a day.
* **R3, half risk after a winning first trade.** If the day's first trade closes with net > Rs 0, the day's second
  trade gets half the risk budget (Rs 1,500, still capped by the day's loss room), sized by the bot's sizer
  (floor; 0 lots = no trade). If the second trade opens before the first has closed, the first is not yet a win and
  the second trade keeps the full budget. "First" and "second" are per strategy.
  Also reported, not judged: the same rule with exactly half the quantity (fractional lots, P&L x 0.5).
* **R4, NIFTY and BANKNIFTY moved the same way since 09:15.** **SKIPPED: no BANKNIFTY data exists in the store**
  (section 3). Not tested, no verdict.
* **R5a, no 0DTE.** No entry on a NIFTY weekly expiry day.
* **R5b, next expiry on expiry day.** On a weekly expiry day, buy the ATM of the next weekly expiry instead (ESTIMATED,
  priced on its own expiry clock); sizing, premium band and exits as in section 4. Data allows this on history
  because the prices are estimated. In the real-quote check it is computed only where the next expiry's ATM quotes were
  recorded at that time; otherwise "not available".

Verdicts: R1, R3, R5a, R5b on history; R2 on the shadow outcomes; R4 skipped. R5a and R5b are judged separately.

## 6. Measures (per rule and for the current rules, on the rule's verdict part)

Each rule is always compared with the current rules on the **same** part (history or shadow).

* **Trades:** filled entries.
* **Win rate:** share of trades with net > Rs 0 (net exactly 0 is not a win).
* **R of a trade:** net Rs / that trade's planned risk at entry (the sizer's risk amount: quantity x (entry - initial
  stop + exit slippage) + charges). **Mean R** = average over trades.
* **99 % CI of mean R:** day-block bootstrap: resample the sessions that have at least one trade under that rule,
  with replacement, 10,000 draws, seed 20261226; mean R of a draw = sum of R / number of trades in the draw;
  percentile interval 0.5 % .. 99.5 %.
* **Total Rs after charges:** sum of net.
* **Max drawdown:** largest fall from a peak of cumulative net Rs, trades in exit-time order, starting at Rs 0.

## 7. Pass rule (fixed now)

A rule **PASSES** only if at least one of these holds on its verdict part:

* **(a)** its 99 % CI lower bound of mean R is above 0; or
* **(b)** its max drawdown is at most 70 % of the current rules' max drawdown (falls by 30 % or more) **and** its mean
  R is not below the current rules' mean R (point estimates).

Otherwise **FAIL**. A rule whose trades are identical to the current rules is **NO EFFECT**, never PASS. R4 is
**SKIPPED**. Known weaknesses, stated before any result: a rule that only removes trades lowers drawdown by trading
less, so the report also shows the share of trades removed and the per-trade result of the kept trades; and R2's
verdict rests on about 30 sessions, so its CI will be wide and a drawdown change there can be luck.

## 8. Also reported (never part of the verdict)

* Every measure by year (2022 .. 2025) on history, and for the 2026-12-18 .. 2026-12-23 sessions.
* Exit reasons per rule (how often R1's break-even stop fired, and how many of those trades would otherwise have
  reached the target or the trail).
* R2: entries refused by the 2-a-day cap and by the 2-losses stop, per strategy; the cross-day version; R2 on history.
* R3: days with a winning first trade, second trades halved / refused for size 0; the fractional version.
* R5: expiry days, trades skipped or moved, and refusals for size 0 or the premium band.
* Real-quote check for R1, R3, R5a, R5b: trades, win rate, mean R, total Rs and max drawdown on the shadow outcomes
  (ORB and VWAP + EMA separately).

## 9. Method limits

ESTIMATED option prices on history (flat VIX IV, no skew, no real quotes, no liquidity filter); 1-minute bars, so the
order of high and low inside a bar is unknown (stop checked first: conservative); one lot size for all years; the
2022-2025 ORB trades were already studied in E1/S7/S8 (the rule values come from the owner, not from tuning on that
data, but the period is not unseen); about 4 years of ORB trades. The shadow outcomes are few (111 trades, about 30
sessions), overlap S9's TEST dates, and come from the harness's sampled quotes (D2 audit: 5-second sampling error).
R4 has no data. A PASS only allows a forward shadow log with the owner's approval; nothing goes into the PAPER bot
without the owner's approval and `/audit-risk`.

## 10. Code and run (Step 2)

New package `research/s10/` and command `python -m research s10`; the result is saved in the existing `reports` table
(no store schema change). Unit tests: break-even price and stop move, R2 bot-wide and cross-day sequencing, R3 day
sequencing, expiry-day skip and next expiry, the bootstrap, drawdown. The full test suite must pass. The report
records the commit of this file.

## 11. Choices confirmed by the owner (26 Dec 2026, before any S10 run)

1. **R2** counts entries and losses over all strategies together within the day (ORB + VWAP + EMA as one bot), so it
   is not a no-op. Because only the shadow outcomes have both strategies, R2 is judged on them (owner's answer). The
   cross-day version is reported, labelled information only, not judged.
2. **R3** is judged with the bot's real sizer (Rs 1,500 budget, floor; 0 lots = no trade). ATM premiums above about
   Rs 90 give 0 lots at Rs 1,500 with a 25 % stop and lot 65, so R3 will often mean "skip the second trade". The
   exact-half version is reported but not judged.
3. The 2026 S9 TEST period of the 1-minute history (2026-01-01 .. 2026-12-17) is **left out entirely**. The shadow
   outcomes stay (owner's answer), with their date overlap stated.
4. Lot size 65 in every year.
5. R5a and R5b are both judged, separately.
