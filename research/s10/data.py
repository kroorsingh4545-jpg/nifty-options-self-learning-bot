"""S10 session data rule (pure): pre-registration section 3, E1's rule with stray bars ignored first."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import time
from typing import TypeVar

SESSION_FIRST_BAR, SESSION_LAST_BAR = time(9, 15), time(15, 29)
V = TypeVar("V")


def clip_to_session(bars: Mapping[time, V]) -> dict[time, V]:
    """Only the bars that START inside 09:15 .. 15:29: a stray pre-open (09:07) or after-close (15:39, 15:59)
    bar is ignored, so it can never exclude an otherwise complete session."""
    return {t: b for t, b in bars.items() if SESSION_FIRST_BAR <= t <= SESSION_LAST_BAR}


__all__ = ["SESSION_FIRST_BAR", "SESSION_LAST_BAR", "clip_to_session"]
