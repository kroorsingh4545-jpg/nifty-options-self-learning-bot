"""TBS shadow tbs.v3 (design ``registration_v3``): tbs.v2 with S1b's stop on the price loss only (pure).

The runner, judgement and report are tbs.v2's (``v2.run`` / ``v2.render``) with tbs.v3's variants. Nothing here
can place an order.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from research.orb_study.options import Fills
from research.tbs_shadow import v2
from research.tbs_shadow.registration_v2 import EVAL_FIRST_SESSION as V2_EVAL_FIRST_SESSION
from research.tbs_shadow.registration_v3 import EVAL_FIRST_SESSION, STUDY_VERSION, VARIANTS
from research.tbs_shadow.simulate import Chain

if EVAL_FIRST_SESSION != V2_EVAL_FIRST_SESSION:  # registered: the count starts on the same session
    raise RuntimeError("tbs.v3 must judge from tbs.v2's first session")


def run(chains: Sequence[Chain], f: Fills, *, data: dict[str, Any] | None = None) -> dict[str, Any]:
    return v2.run(chains, f, data=data, variants=VARIANTS, version=STUDY_VERSION)


render = v2.render

__all__ = ["render", "run"]
