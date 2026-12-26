"""S10 day engine (pure): the bot's sizer and daily rules, applied in time order, plus R2 / R3.

Research may not import ``risk/``, so the two pieces of the bot this needs are restated here and
parity-tested against the bot's own code (``tests/unit/test_s10.py``):

* ``size_qty`` = ``risk.position_sizer.size_position`` (no freeze quantity, no ML multiplier);
* ``run`` applies ``risk.daily_loss_guard.DailyLossGuard`` + the risk manager's open-trade caps and loss
  room: per strategy at most ``max_trades_per_day`` entries, ``max_open_per_strategy`` open, a cool-down after
  a losing exit, a pause after ``max_consecutive_losses`` losses in a row, the daily loss limit; globally the
  daily loss limit and ``max_open_global``. The day state resets every day, as in the bot.

Simplifications (stated in the report): the loss limits use realized P&L plus the open trades' INITIAL stop
risk (the bot also marks open trades to market and counts a trailed stop above entry as 0 risk); an exit at
the same minute as a new signal is processed first.

Each candidate trade knows how to size itself for a budget and how it ends for a quantity, so the same
engine runs the history (ESTIMATED prices) and the shadow outcomes (recorded quotes).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

CostFn = Callable[[int, float, float], float]  # (quantity, entry price, exit price) -> round-trip rupees


@dataclass(frozen=True)
class Limits:
    """The bot's per-strategy and global limits (values from the bot configuration, via the composition root)."""

    risk_per_trade: float = 3000.0
    strategy_daily_loss: float = 5000.0
    max_trades_per_day: int = 4
    max_open_per_strategy: int = 2
    cooldown_minutes: float = 15.0
    max_consecutive_losses: int = 3
    global_daily_loss: float = 10000.0
    max_open_global: int = 4
    capital: float = 100000.0  # per strategy: the sizer's margin cap
    margin_buffer: float = 0.02


def size_qty(*, entry: float, stop: float, lot: int, budget: float, capital: float, exit_slip: float,
             cost_fn: CostFn | None, margin_buffer: float = 0.02) -> tuple[int, float]:
    """``risk.position_sizer.size_position``: (quantity, risk amount); (0, 0.0) = the bot refuses (size zero)."""
    if entry <= 0 or lot <= 0:
        raise ValueError("entry and lot must be positive")
    rpu = entry - stop + max(0.0, exit_slip)
    if stop <= 0 or stop >= entry:
        return 0, 0.0
    budget = max(0.0, budget)
    lots_by_risk = math.floor(budget / (rpu * lot) + 1e-9)
    lots_by_margin = math.floor(max(0.0, capital) / (entry * lot * (1 + margin_buffer)) + 1e-9)
    lots = max(0, min(lots_by_risk, lots_by_margin))
    while lots > 0:
        qty = lots * lot
        risk = qty * rpu + (cost_fn(qty, entry, stop) if cost_fn else 0.0)
        if risk <= budget + 1e-9:
            return qty, round(risk, 2)
        lots -= 1
    return 0, 0.0


def breakeven_level(entry_fill: float, qty: int, sell: Callable[[float], float],
                    charges: Callable[[int, float, float], float], tick: float, max_steps: int = 100_000) -> float:
    """R1: the lowest tick price L (>= entry_fill) at which closing ``qty`` at ``sell(L)`` (the fill after the
    exit spread and slippage) nets >= Rs 0 after both orders' ``charges(qty, buy, sell)``."""
    start = math.ceil(entry_fill / tick - 1e-9)
    for k in range(start, start + max_steps):
        level = round(k * tick, 2)
        fill = sell(level)
        if (fill - entry_fill) * qty - charges(qty, entry_fill, fill) >= -1e-9:
            return level
    raise ValueError("no break-even price found")


@dataclass(frozen=True)
class Outcome:
    exit_at: datetime
    net: float
    reason: str
    flags: tuple[str, ...] = ()


@dataclass
class Candidate:
    """A signal the bot would act on, if its day rules allow it."""

    key: str
    strategy: str
    day: date
    entry_at: datetime
    size: Callable[[float], tuple[int, float]]  # budget -> (quantity, risk amount)
    outcome: Callable[[int], Outcome]  # quantity -> how the trade ends
    refusal: str | None = None  # refused before the day rules (premium band, no price, ...)
    info: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Policy:
    """The rule variant: None / False everywhere = the current rules."""

    name: str
    bot_max_entries: int | None = None  # R2: entries a day over all strategies together
    bot_losses_in_a_row: int | None = None  # R2: stop all entries for the day after this many losses in a row
    streak_across_days: bool = False  # R2 cross-day: the losses-in-a-row count does not reset at the day start
    half_after_first_win: bool = False  # R3
    half_share: float = 0.5
    half_exact: bool = False  # R3 exact-half (information only): full-budget size, P&L and risk x half_share


@dataclass(frozen=True)
class Trade:
    key: str
    strategy: str
    day: date
    entry_at: datetime
    exit_at: datetime
    qty: float
    risk: float
    net: float
    reason: str
    flags: tuple[str, ...] = ()

    @property
    def r(self) -> float:
        return self.net / self.risk if self.risk > 0 else 0.0


@dataclass
class RunResult:
    policy: str
    trades: list[Trade]
    refused: dict[str, int]
    counts: dict[str, int]


@dataclass
class _Strat:
    realized: float = 0.0
    consecutive: int = 0
    last_loss_at: datetime | None = None
    trades: int = 0
    first_key: str | None = None
    first_net: float | None = None  # set when the day's first trade has closed


@dataclass
class _Open:
    exit_at: datetime
    entry_at: datetime
    key: str
    strategy: str
    net: float
    risk: float


def run(candidates: Iterable[Candidate], policy: Policy, limits: Limits) -> RunResult:
    """Every candidate in time order through the bot's day rules and the policy."""
    by_day: dict[date, list[Candidate]] = {}
    for c in candidates:
        by_day.setdefault(c.day, []).append(c)
    trades: list[Trade] = []
    refused: dict[str, int] = {}
    counts = {"halved": 0, "r2_cap_refused": 0, "r2_stop_refused": 0}
    streak = 0
    cooldown = timedelta(minutes=limits.cooldown_minutes)

    def refuse(why: str) -> None:
        refused[why] = refused.get(why, 0) + 1

    for day in sorted(by_day):
        if not policy.streak_across_days:
            streak = 0
        st: dict[str, _Strat] = {}
        open_: list[_Open] = []
        bot_entries = 0
        stopped = False

        def close_until(t: datetime | None, st: dict[str, _Strat] = st, open_: list[_Open] = open_) -> None:
            nonlocal streak, stopped
            due = sorted((o for o in open_ if t is None or o.exit_at <= t),
                         key=lambda o: (o.exit_at, o.entry_at, o.key))
            for o in due:
                open_.remove(o)
                s = st[o.strategy]
                s.realized += o.net
                if o.net < 0:
                    s.consecutive += 1
                    s.last_loss_at = o.exit_at
                else:
                    s.consecutive = 0
                if o.key == s.first_key:
                    s.first_net = o.net
                if policy.bot_losses_in_a_row is not None:
                    streak = streak + 1 if o.net < 0 else 0
                    if streak >= policy.bot_losses_in_a_row:
                        stopped = True
                        if policy.streak_across_days:
                            streak = 0

        for c in sorted(by_day[day], key=lambda x: (x.entry_at, x.key)):
            close_until(c.entry_at)
            if c.refusal is not None:
                refuse(c.refusal)
                continue
            s = st.setdefault(c.strategy, _Strat())
            realized_all = sum(x.realized for x in st.values())
            loss_s, loss_all = max(0.0, -s.realized), max(0.0, -realized_all)
            why = None
            if loss_all >= limits.global_daily_loss - 1e-9:
                why = "GLOBAL_DAILY_LOSS_LIMIT"
            elif loss_s >= limits.strategy_daily_loss - 1e-9:
                why = "STRATEGY_DAILY_LOSS_LIMIT"
            elif s.consecutive >= limits.max_consecutive_losses:
                why = "PAUSED_CONSECUTIVE_LOSSES"
            elif s.trades >= limits.max_trades_per_day:
                why = "DAILY_TRADE_CAP"
            elif s.last_loss_at is not None and c.entry_at - s.last_loss_at < cooldown:
                why = "COOLDOWN_AFTER_LOSS"
            elif sum(1 for o in open_ if o.strategy == c.strategy) >= limits.max_open_per_strategy:
                why = "STRATEGY_OPEN_CAP"
            elif len(open_) >= limits.max_open_global:
                why = "GLOBAL_OPEN_CAP"
            elif policy.bot_max_entries is not None and bot_entries >= policy.bot_max_entries:
                why = "R2_TWO_ENTRIES_A_DAY"
                counts["r2_cap_refused"] += 1
            elif stopped:
                why = "R2_STOP_AFTER_LOSSES_IN_A_ROW"
                counts["r2_stop_refused"] += 1
            if why is not None:
                refuse(why)
                continue
            open_s = sum(o.risk for o in open_ if o.strategy == c.strategy)
            open_all = sum(o.risk for o in open_)
            strategy_left = limits.strategy_daily_loss - max(loss_s, -s.realized + open_s)
            global_left = limits.global_daily_loss - max(loss_all, -realized_all + open_all)
            room = max(0.0, min(limits.risk_per_trade, strategy_left, global_left))
            half = (policy.half_after_first_win and s.trades == 1 and s.first_net is not None and s.first_net > 0)
            budget = min(room, limits.risk_per_trade * policy.half_share) if half and not policy.half_exact else room
            qty, risk = c.size(budget)
            if qty <= 0:
                refuse("SIZE_ZERO_HALF_BUDGET" if half and not policy.half_exact else "SIZE_ZERO")
                continue
            out = c.outcome(qty)
            net, q_eff, flags = out.net, float(qty), out.flags
            if half:
                counts["halved"] += 1
                flags = (*flags, "half_risk")
                if policy.half_exact:
                    net, risk, q_eff = net * policy.half_share, risk * policy.half_share, qty * policy.half_share
            s.trades += 1
            bot_entries += 1
            if s.trades == 1:
                s.first_key = c.key
            open_.append(_Open(out.exit_at, c.entry_at, c.key, c.strategy, net, risk))
            trades.append(Trade(c.key, c.strategy, day, c.entry_at, out.exit_at, q_eff, risk, round(net, 2),
                                out.reason, flags))
        close_until(None)
    return RunResult(policy.name, trades, refused, counts)


def identical(a: Sequence[Trade], b: Sequence[Trade]) -> bool:
    """Same trades, same sizes, same results."""
    def sig(ts: Sequence[Trade]) -> list[tuple[str, float, float]]:
        return sorted((t.key, round(t.qty, 4), round(t.net, 2)) for t in ts)
    return sig(a) == sig(b)


__all__ = ["Candidate", "CostFn", "Limits", "Outcome", "Policy", "RunResult", "Trade", "breakeven_level",
           "identical", "run", "size_qty"]
