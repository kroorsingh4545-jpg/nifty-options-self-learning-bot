# Study T2: Monte Carlo drawdowns of defined-risk premium selling: findings (t2.v1)

Design: `docs/t2-montecarlo-preregistration.md` (fingerprint `deccdf16...6a2`), run 2026-12-05 with
`python -m research mc-drawdown` (10,000 paths x 250 days, seed 20261208, 324 scenarios; JSON stored in the research
database as `t2_montecarlo_drawdown`). **The loss shapes are assumptions, not measured results.** Nothing here
changes a size, a limit or the PAPER bot.

## Answers in plain words

1. **With no edge, no size that actually trades passes the registered test.** At expectancy 0 the median longest
   drawdown lasts **149-155 trading days** (BASE) whatever the size, well over the 60-day limit. Duration does not
   shrink with size; only an edge shortens it.
2. **The literal registered result ("largest acceptable: Rs 1,500 / Rs 2,000") is vacuous.** Those are the scenarios
   where the risk budget is smaller than one lot's max loss (Rs 2,000 or Rs 3,000), so the strategy never trades and
   has no drawdown. Counting only budgets that trade, the answer is **none** in all 27 (regime, shape, lot) cells.
   The report shows both lines.
3. **Depth at Rs 3,000 per trade, zero edge, one trade a day (BASE):** 95th-percentile one-year drawdown Rs
   33,000-49,000 per strategy (33-49 % of its Rs 1 lakh), P(drawdown > 20 %) **31-65 %**. At Rs 1,000 per trade:
   Rs 11,000-16,000, P(> 20 %) **0.03-1.1 %**. At Rs 2,000: Rs 22,000-33,000, P(> 20 %) 8-31 %. Both strategies
   losing on the same days (SAME_DAY) changes nothing per strategy but **doubles the combined drawdown**: 95th
   percentile Rs 65,000-97,000 of the Rs 2 lakh at Rs 3,000 (independent: Rs 45,000-68,000).
4. **Rs 3,000 fits the daily caps with one trade per strategy per day** (BASE, SAME_DAY): no simulated day lost more
   than Rs 5,000 per strategy or Rs 10,000 overall. **It breaks only in STRESS** (4 trades a day, both strategies
   losing together, max loss 1.25 R for legging / latency failures): 18 of 27 STRESS cells had days above the Rs 5,000
   cap (up to 3.4 % of days with the credit-spread shape). The guard sizes to the remaining allowance, but a loss
   larger than the defined max loss overshoots it.
5. **Four trades a day of premium selling is the dangerous case:** at zero edge (and 1.25 R tails) the 95th
   percentile drawdown is 63-153 % of strategy capital at Rs 3,000.
6. **With a small edge (+0.05 R per trade, descriptive only):** BASE at Rs 3,000 still has P(> 20 %) of 3-30 % and
   median longest drawdowns of 54-76 days; at Rs 1,000 it is 0-0.05 % and the same durations.

## What it means for sizing (informs only)

* For a hedged S1 / S2 test with no proven edge, **about Rs 1,000 of max loss per trade and one trade per strategy
  per day** keeps a one-year drawdown under 20 % of strategy capital in about 99 % of paths; Rs 2,000 fails in 8-31 %
  and Rs 3,000 in 31-65 %.
* S1 and S2 sell the same market on the same day: plan for them to lose together (the SAME_DAY combined figures).
* Long drawdowns (about 150 trading days at zero edge) are normal for these shapes; a paper test needs months, not
  weeks, before a drawdown says anything.
* The STRESS overshoot shows why all-legs-or-none execution and a position-level stop (Phase-1 gaps 2 and 3) matter:
  the caps assume the loss stops at the defined max loss.

## Limits

Assumed shapes; independent days (no volatility clustering); R includes costs by assumption; sequential trades;
lot granularity only through max loss per lot; the guard's global allowance is replayed from the two strategies'
losses (conservative: a profit in one strategy does not free budget for the other).
