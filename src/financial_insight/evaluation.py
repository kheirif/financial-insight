"""Small deterministic utilities for calibration and walk-forward evaluation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from math import isfinite
from typing import Iterable, Mapping, Sequence

from .domain import require_aware_utc


def _probability(value: float, name: str) -> float:
    numeric = float(value)
    if not isfinite(numeric) or not 0.0 <= numeric <= 1.0:
        raise ValueError(f"{name} must be a finite probability in [0, 1]")
    return numeric


def bayes_update(
    prior: float,
    likelihood_if_true: float,
    likelihood_if_false: float,
) -> float:
    """Update a binary prior with the likelihood of one observed item of evidence."""

    p = _probability(prior, "prior")
    lt = _probability(likelihood_if_true, "likelihood_if_true")
    lf = _probability(likelihood_if_false, "likelihood_if_false")
    denominator = p * lt + (1.0 - p) * lf
    if denominator == 0.0:
        raise ValueError("evidence has zero probability under both hypotheses")
    return (p * lt) / denominator


def brier_score(probabilities: Sequence[float], outcomes: Sequence[int | bool]) -> float:
    """Return the mean squared probability error for binary forecasts."""

    if len(probabilities) != len(outcomes):
        raise ValueError("probabilities and outcomes must have equal length")
    if not probabilities:
        raise ValueError("at least one forecast is required")
    checked = [_probability(value, "forecast probability") for value in probabilities]
    encoded: list[int] = []
    for outcome in outcomes:
        if outcome not in (0, 1, False, True):
            raise ValueError("outcomes must be binary")
        encoded.append(int(outcome))
    return sum((forecast - outcome) ** 2 for forecast, outcome in zip(checked, encoded)) / len(checked)


def normalize_probabilities(values: Mapping[str, float]) -> dict[str, float]:
    """Normalize non-negative scenario weights to a probability distribution."""

    if not values:
        raise ValueError("at least one scenario is required")
    checked: dict[str, float] = {}
    for name, value in values.items():
        numeric = float(value)
        if not name.strip():
            raise ValueError("scenario names must be non-empty")
        if not isfinite(numeric) or numeric < 0.0:
            raise ValueError("scenario weights must be finite and non-negative")
        checked[name] = numeric
    total = sum(checked.values())
    if total <= 0.0:
        raise ValueError("scenario weights must have a positive total")
    return {name: value / total for name, value in checked.items()}


def scenario_weighted_value(
    probabilities: Mapping[str, float], values: Mapping[str, float]
) -> float:
    """Calculate a scenario-weighted value after validating a full distribution."""

    if set(probabilities) != set(values):
        raise ValueError("probabilities and values must use the same scenario names")
    checked = {name: _probability(value, name) for name, value in probabilities.items()}
    if abs(sum(checked.values()) - 1.0) > 1e-9:
        raise ValueError("scenario probabilities must sum to 1")
    return sum(checked[name] * float(values[name]) for name in checked)


@dataclass(frozen=True, slots=True)
class WalkForwardSplit:
    train: range
    validation: range
    test: range


def walk_forward_splits(
    sample_count: int,
    *,
    minimum_train_size: int,
    validation_size: int,
    test_size: int,
    step_size: int | None = None,
) -> list[WalkForwardSplit]:
    """Create expanding-window, chronologically ordered evaluation splits."""

    sizes = (sample_count, minimum_train_size, validation_size, test_size)
    if any(not isinstance(value, int) or value <= 0 for value in sizes):
        raise ValueError("sample and window sizes must be positive integers")
    step = test_size if step_size is None else step_size
    if not isinstance(step, int) or step <= 0:
        raise ValueError("step_size must be a positive integer")

    splits: list[WalkForwardSplit] = []
    train_end = minimum_train_size
    while train_end + validation_size + test_size <= sample_count:
        validation_end = train_end + validation_size
        test_end = validation_end + test_size
        splits.append(
            WalkForwardSplit(
                train=range(0, train_end),
                validation=range(train_end, validation_end),
                test=range(validation_end, test_end),
            )
        )
        train_end += step
    return splits


def assert_available_by(
    available_times: Iterable[datetime], cutoff: datetime
) -> None:
    """Raise when any feature or evidence item was unavailable at the cutoff."""

    normalized_cutoff = require_aware_utc(cutoff, "cutoff")
    violations = [
        require_aware_utc(value, "available_to_model_at")
        for value in available_times
        if require_aware_utc(value, "available_to_model_at") > normalized_cutoff
    ]
    if violations:
        earliest = min(violations).isoformat()
        raise ValueError(
            f"point-in-time leakage: evidence first available at {earliest} exceeds cutoff"
        )
