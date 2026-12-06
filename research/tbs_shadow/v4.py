"""TBS shadow tbs.v4 (design ``registration_v4``): tbs.v3 plus S1c, wings at the recorded 0.15-delta strike (pure).

The runner, judgement and report are tbs.v2's (``v2.run`` / ``v2.render``) with tbs.v4's six variants and its
Bonferroni confidence over six. Nothing here can place an order.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from research.orb_study.options import Fills
from research.tbs_shadow import v2
from research.tbs_shadow.registration_v3 import EVAL_FIRST_SESSION as V3_EVAL_FIRST_SESSION
from research.tbs_shadow.registration_v4 import CONFIDENCE, EVAL_FIRST_SESSION, STUDY_VERSION, VARIANTS
from research.tbs_shadow.simulate import Chain

if EVAL_FIRST_SESSION != V3_EVAL_FIRST_SESSION:  # registered: the count starts on the same session
    raise RuntimeError("tbs.v4 must judge from tbs.v3's first session")


def run(chains: Sequence[Chain], f: Fills, *, data: dict[str, Any] | None = None) -> dict[str, Any]:
    return v2.run(chains, f, data=data, variants=VARIANTS, version=STUDY_VERSION, confidence=CONFIDENCE)


render = v2.render

__all__ = ["render", "run"]
