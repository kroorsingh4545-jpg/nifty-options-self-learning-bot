"""S9 models and metrics (PREREGISTRATION.md sections 7 and 9).

* ``Logistic``: L2 logistic regression on standardised features, fitted with
  scipy L-BFGS (objective 0.5 * |w|^2 + C * sum of log-losses; the intercept is
  not penalised).
* ``Boosted``: LightGBM's native API with small trees, one thread, deterministic.
* Metrics: accuracy (predict up when p > 0.5), log-loss with clipped
  probabilities, and a block bootstrap of accuracy by session.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import lightgbm as lgb
import numpy as np
from scipy.optimize import minimize  # type: ignore[import-untyped]  # installed with lightgbm (it requires scipy)

CLIP = 1e-6
BOOT_DRAWS = 10_000
BOOT_SEED = 20261219
GBM_SEED = 9


def accuracy(y: np.ndarray, p: np.ndarray) -> float:
    return float(np.mean((p > 0.5).astype(int) == y))


def log_loss(y: np.ndarray, p: np.ndarray) -> float:
    q = np.clip(p, CLIP, 1 - CLIP)
    return float(-np.mean(y * np.log(q) + (1 - y) * np.log(1 - q)))


def block_bootstrap_accuracy(correct: np.ndarray, day: np.ndarray, *, draws: int = BOOT_DRAWS,
                             seed: int = BOOT_SEED, level: float = 0.95) -> tuple[float, float]:
    """Percentile interval of accuracy when whole sessions are resampled with replacement."""
    days, inv = np.unique(day, return_inverse=True)
    hits = np.bincount(inv, weights=correct.astype(float), minlength=days.size)
    n = np.bincount(inv, minlength=days.size).astype(float)
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, days.size, size=(draws, days.size))
    acc = hits[idx].sum(axis=1) / n[idx].sum(axis=1)
    lo, hi = np.quantile(acc, [(1 - level) / 2, 1 - (1 - level) / 2])
    return float(lo), float(hi)


def _sigmoid(z: np.ndarray) -> np.ndarray:
    return np.asarray(1.0 / (1.0 + np.exp(-np.clip(z, -35, 35))), dtype=float)


@dataclass
class Logistic:
    c: float
    mean: np.ndarray = field(default_factory=lambda: np.zeros(0))
    scale: np.ndarray = field(default_factory=lambda: np.ones(0))
    w: np.ndarray = field(default_factory=lambda: np.zeros(0))
    b: float = 0.0

    def fit(self, x: np.ndarray, y: np.ndarray) -> Logistic:
        self.mean = x.mean(axis=0)
        sd = x.std(axis=0)
        self.scale = np.where(sd > 0, sd, 1.0)
        z = (x - self.mean) / self.scale
        k = z.shape[1]

        def obj(theta: np.ndarray) -> tuple[float, np.ndarray]:
            w, b = theta[:k], theta[k]
            s = z @ w + b
            # log(1 + e^s) - y * s, computed stably
            loss = np.logaddexp(0.0, s) - y * s
            p = _sigmoid(s)
            g = p - y
            f = 0.5 * float(w @ w) + self.c * float(loss.sum())
            grad = np.concatenate((w + self.c * (z.T @ g), [self.c * float(g.sum())]))
            return f, grad

        res = minimize(obj, np.zeros(k + 1), jac=True, method="L-BFGS-B", options={"maxiter": 1000})
        self.w, self.b = res.x[:k], float(res.x[k])
        return self

    def predict(self, x: np.ndarray) -> np.ndarray:
        return _sigmoid(((x - self.mean) / self.scale) @ self.w + self.b)

    def importance(self, names: tuple[str, ...]) -> dict[str, float]:
        """Standardised coefficients."""
        return {n: round(float(v), 4) for n, v in zip(names, self.w, strict=True)}


@dataclass
class Boosted:
    max_depth: int
    num_leaves: int
    learning_rate: float
    n_estimators: int
    booster: Any = None

    def params(self) -> dict[str, Any]:
        return {"objective": "binary", "max_depth": self.max_depth, "num_leaves": self.num_leaves,
                "learning_rate": self.learning_rate, "min_data_in_leaf": 200, "bagging_fraction": 0.8,
                "bagging_freq": 1, "feature_fraction": 0.8, "lambda_l2": 1.0, "seed": GBM_SEED,
                "num_threads": 1, "deterministic": True, "force_row_wise": True, "verbose": -1}

    def fit(self, x: np.ndarray, y: np.ndarray) -> Boosted:
        self.booster = lgb.train(self.params(), lgb.Dataset(x, label=y), num_boost_round=self.n_estimators)
        return self

    def predict(self, x: np.ndarray) -> np.ndarray:
        return np.asarray(self.booster.predict(x), dtype=float)

    def importance(self, names: tuple[str, ...]) -> dict[str, float]:
        """Total gain per feature."""
        gain = self.booster.feature_importance(importance_type="gain")
        return {n: round(float(v), 2) for n, v in zip(names, gain, strict=True)}


Model = Logistic | Boosted

LOGISTIC_GRID: tuple[dict[str, Any], ...] = tuple({"c": c} for c in (0.01, 0.1, 1.0, 10.0))
BOOSTED_GRID: tuple[dict[str, Any], ...] = tuple(
    {"max_depth": d, "num_leaves": nl, "learning_rate": lr, "n_estimators": n}
    for d, nl in ((2, 4), (3, 8)) for lr in (0.02, 0.05) for n in (100, 300))


def make(family: str, settings: dict[str, Any]) -> Model:
    if family == "logistic":
        return Logistic(**settings)
    if family == "boosted":
        return Boosted(**settings)
    raise ValueError(family)


def coin_flip_log_loss() -> float:
    return math.log(2.0)


__all__ = ["BOOSTED_GRID", "LOGISTIC_GRID", "Boosted", "Logistic", "Model", "accuracy", "block_bootstrap_accuracy",
           "coin_flip_log_loss", "log_loss", "make"]
