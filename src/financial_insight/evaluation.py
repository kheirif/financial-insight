from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Iterable, Sequence

from .models import ensure_utc


def brier_score(probabilities: Iterable[float], outcomes: Iterable[int]) -> float:
    probability_list = list(probabilities)
    outcome_list = list(outcomes)
    if not probability_list:
        raise ValueError("at least one forecast is required")
    if len(probability_list) != len(outcome_list):
        raise ValueError("probabilities and outcomes must have equal length")
    for probability in probability_list:
        if not 0.0 <= probability <= 1.0:
            raise ValueError("probabilities must be between 0 and 1")
    for outcome in outcome_list:
        if outcome not in {0, 1}:
            raise ValueError("outcomes must be binary")
    return sum(
        (probability - outcome) ** 2
        for probability, outcome in zip(probability_list, outcome_list, strict=True)
    ) / len(probability_list)


@dataclass(frozen=True, slots=True)
class WalkForwardSplit:
    train_indices: tuple[int, ...]
    test_indices: tuple[int, ...]


def walk_forward_splits(
    timestamps: Sequence[datetime],
    *,
    minimum_train_size: int,
    test_size: int,
    step_size: int | None = None,
    embargo_size: int = 0,
) -> list[WalkForwardSplit]:
    if minimum_train_size < 1:
        raise ValueError("minimum_train_size must be positive")
    if test_size < 1:
        raise ValueError("test_size must be positive")
    if embargo_size < 0:
        raise ValueError("embargo_size must not be negative")
    step = test_size if step_size is None else step_size
    if step < 1:
        raise ValueError("step_size must be positive")

    normalized = [ensure_utc(item, "timestamp") for item in timestamps]
    if any(right <= left for left, right in zip(normalized, normalized[1:])):
        raise ValueError("timestamps must be strictly increasing")

    splits: list[WalkForwardSplit] = []
    train_end = minimum_train_size
    while True:
        test_start = train_end + embargo_size
        test_end = test_start + test_size
        if test_end > len(normalized):
            break
        splits.append(
            WalkForwardSplit(
                train_indices=tuple(range(0, train_end)),
                test_indices=tuple(range(test_start, test_end)),
            )
        )
        train_end += step
    return splits
