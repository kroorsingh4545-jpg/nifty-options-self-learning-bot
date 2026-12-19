# S9 - Honest ML direction test: report

**FAIL.** On 2026 data it had never seen, the best model (logistic regression) called NIFTY's next-30-minute direction right 51.1 % of the time (a coin flip gets 50 %; 95 % range 49.5 % to 52.8 %).
Trading every call with 1 lot of an ATM option for 30 minutes would have lost Rs 540,037 after costs over 4,935 trades (profit factor 0.793).
It failed test(s) A, B, C, D of the pre-registered rule, so the answer is no: these models do not predict 30-minute direction well enough to trade after costs.
Meaning: do not use an ML direction call as a trading signal; the bot's ML filter stays off.

Pre-registration: `research/s9/PREREGISTRATION.md`, commit `f9c89af` (before any 2026 result).

## Verdict (pre-registered A-D, 2026 TEST)

| Test | Rule | Result | Pass |
|---|---|---|---|
| A | accuracy >= 53 % and 95 % CI low > 50 % | 51.1 % (CI 49.5 % .. 52.8 %) | no |
| B | log-loss below both baselines | model 0.69411 vs coin 0.69315, always-up 0.69421 | no |
| C | net after costs > 0 and profit factor > 1.1 | Rs -540,037, PF 0.793 | no |
| D | works in >= 3 of 4 quarters | 0 (none) | no |
| | **verdict** | | **FAIL** |

Best model (picked on 2025): logistic regression `{'c': 10.0}`, refit on 2022-2025. TEST: 4,935 decision points on 235 sessions (2026-01-01 .. 2026-12-17).

## 2026 by quarter

| Quarter | Points | Accuracy | Trades | Net after costs |
|---|---|---|---|---|
| 2026-Q1 | 1,260 | 51.8 % | 1,260 | Rs -74,187 |
| 2026-Q2 | 1,260 | 51.0 % | 1,260 | Rs -167,630 |
| 2026-Q3 | 1,365 | 48.9 % | 1,365 | Rs -220,547 |
| 2026-Q4 | 1,050 | 53.2 % | 1,050 | Rs -77,672 |

## Trading rule (1 lot ATM, approximated as in E1, every decision point)

Trades 4,935 (not priced: 0), net Rs -540,037, mean per trade Rs -109, winning share 46.1 %, profit factor 0.793.

## Baselines on 2026

Coin flip: accuracy 50 %, log-loss 0.69315. Always up: accuracy 49.2 %, log-loss 0.69421 (probability 0.5163 = up-share of 2022-2025).

## Also reported (not part of the verdict)

Accuracy by decision time:

| Time | Points | Accuracy |
|---|---|---|
| 09:30 | 235 | 54.5 % |
| 09:45 | 235 | 47.7 % |
| 10:00 | 235 | 49.4 % |
| 10:15 | 235 | 53.6 % |
| 10:30 | 235 | 49.4 % |
| 10:45 | 235 | 49.4 % |
| 11:00 | 235 | 47.2 % |
| 11:15 | 235 | 48.1 % |
| 11:30 | 235 | 54.0 % |
| 11:45 | 235 | 52.8 % |
| 12:00 | 235 | 49.8 % |
| 12:15 | 235 | 50.6 % |
| 12:30 | 235 | 50.6 % |
| 12:45 | 235 | 50.6 % |
| 13:00 | 235 | 48.9 % |
| 13:15 | 235 | 51.1 % |
| 13:30 | 235 | 51.9 % |
| 13:45 | 235 | 54.5 % |
| 14:00 | 235 | 56.6 % |
| 14:15 | 235 | 50.6 % |
| 14:30 | 235 | 51.9 % |

Accuracy by volatility bucket (rv30 terciles from TRAIN):

| Bucket | Points | Accuracy |
|---|---|---|
| high | 1721 | 53.7 % |
| medium | 1755 | 51.3 % |
| low | 1459 | 47.8 % |

Confidence > 60 %: 27 points, accuracy 44.4 %.

Feature importance (best model):

| Feature | Importance |
|---|---|
| ema9_slope | -0.1872 |
| ema21_slope | 0.1606 |
| ret_open | 0.0651 |
| gap | 0.0598 |
| dow | -0.0441 |
| r30 | -0.0427 |
| dte | 0.0419 |
| vix_chg | 0.0402 |
| r5 | 0.0262 |
| rv30 | -0.0251 |
| or_pos | 0.023 |
| atr14 | 0.0225 |
| tod | -0.0197 |
| r15 | 0.0108 |
| or_width | 0.0106 |
| dist_twap | 0.0093 |
| r60 | -0.0076 |
| vix | -0.005 |

## Model selection on VALIDATION (2025)

Points: train 15,498, validation 5,208. Up-share: train 51.9 %, validation 50.9 %. Coin-flip log-loss 0.69315.

| Family | Settings | Validation log-loss | Validation accuracy |
|---|---|---|---|
| logistic | `{'c': 0.01}` | 0.69221 | 51.9 % |
| logistic | `{'c': 0.1}` | 0.69209 | 52.0 % |
| logistic | `{'c': 1.0}` | 0.69206 | 52.0 % |
| logistic | `{'c': 10.0}` | 0.69205 | 52.0 % |
| boosted | `{'max_depth': 2, 'num_leaves': 4, 'learning_rate': 0.02, 'n_estimators': 100}` | 0.69236 | 51.8 % |
| boosted | `{'max_depth': 2, 'num_leaves': 4, 'learning_rate': 0.02, 'n_estimators': 300}` | 0.69305 | 52.3 % |
| boosted | `{'max_depth': 2, 'num_leaves': 4, 'learning_rate': 0.05, 'n_estimators': 100}` | 0.69293 | 52.2 % |
| boosted | `{'max_depth': 2, 'num_leaves': 4, 'learning_rate': 0.05, 'n_estimators': 300}` | 0.69553 | 51.7 % |
| boosted | `{'max_depth': 3, 'num_leaves': 8, 'learning_rate': 0.02, 'n_estimators': 100}` | 0.6928 | 52.3 % |
| boosted | `{'max_depth': 3, 'num_leaves': 8, 'learning_rate': 0.02, 'n_estimators': 300}` | 0.69421 | 51.8 % |
| boosted | `{'max_depth': 3, 'num_leaves': 8, 'learning_rate': 0.05, 'n_estimators': 100}` | 0.69399 | 52.0 % |
| boosted | `{'max_depth': 3, 'num_leaves': 8, 'learning_rate': 0.05, 'n_estimators': 300}` | 0.69697 | 51.0 % |

Best: logistic regression `{'c': 10.0}` (validation log-loss 0.69205).

## Walk-forward by quarter (stability only)

| Quarter | Points | Up-share | Logistic acc | Logistic log-loss | Boosted acc | Boosted log-loss |
|---|---|---|---|---|---|---|
| 2023-Q1 | 1,302 | 47.2 % | 50.5 % | 0.70045 | 46.5 % | 0.7001 |
| 2023-Q2 | 1,260 | 56.3 % | 50.6 % | 0.6943 | 54.1 % | 0.69171 |
| 2023-Q3 | 1,323 | 51.0 % | 53.4 % | 0.69081 | 51.5 % | 0.69306 |
| 2023-Q4 | 1,260 | 54.4 % | 54.0 % | 0.6905 | 53.6 % | 0.69028 |
| 2024-Q1 | 1,281 | 52.0 % | 52.8 % | 0.69161 | 51.8 % | 0.69165 |
| 2024-Q2 | 1,260 | 53.5 % | 50.5 % | 0.69833 | 53.0 % | 0.69151 |
| 2024-Q3 | 1,344 | 53.6 % | 52.0 % | 0.69032 | 53.8 % | 0.68927 |
| 2024-Q4 | 1,281 | 46.6 % | 51.0 % | 0.69495 | 49.9 % | 0.69597 |
| 2025-Q1 | 1,302 | 51.9 % | 50.5 % | 0.69417 | 51.2 % | 0.69303 |
| 2025-Q2 | 1,281 | 51.1 % | 53.7 % | 0.68997 | 51.4 % | 0.6928 |
| 2025-Q3 | 1,344 | 48.0 % | 51.4 % | 0.69422 | 50.7 % | 0.69307 |
| 2025-Q4 | 1,281 | 52.8 % | 52.2 % | 0.69028 | 53.1 % | 0.69084 |

## Data

NIFTY 50 index 1-minute bars (no futures history in the store; the index has no volume, so `dist_twap` stands in for VWAP distance). PCR / OI exist only from 2026-11-16 (all inside TEST) and are not used by any model. Inside a feature window a missing minute is carried forward from the last earlier minute.

Dropped decision points: {'points': 0, 'sessions_without_inputs': 0}.

Skipped sessions (6):

- 2024-03-02: last bar 12:29 (not 15:29)
- 2024-05-18: last bar 12:29 (not 15:29)
- 2025-10-21: first bar 13:45 (not 09:15)
- 2026-11-08: first bar 14:20 (not 09:15)
- 2026-11-30: close-check: flagged Upstox daily close
- 2026-12-07: close-check: flagged Upstox daily close
