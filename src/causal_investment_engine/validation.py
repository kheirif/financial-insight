from __future__ import annotations

from collections.abc import Sequence


def brier_score(probabilities: Sequence[float], outcomes: Sequence[int]) -> float:
    if len(probabilities) != len(outcomes) or not probabilities:
        raise ValueError("probabilities and outcomes must be non-empty and equal length")
    total = 0.0
    for probability, outcome in zip(probabilities, outcomes, strict=True):
        if not 0.0 <= probability <= 1.0:
            raise ValueError("probabilities must be between 0 and 1")
        if outcome not in (0, 1):
            raise ValueError("outcomes must be binary")
        total += (probability - outcome) ** 2
    return total / len(probabilities)


def expected_calibration_error(
    probabilities: Sequence[float], outcomes: Sequence[int], *, bins: int = 10
) -> float:
    if len(probabilities) != len(outcomes) or not probabilities:
        raise ValueError("probabilities and outcomes must be non-empty and equal length")
    if bins <= 0:
        raise ValueError("bins must be positive")

    bucketed: list[list[tuple[float, int]]] = [[] for _ in range(bins)]
    for probability, outcome in zip(probabilities, outcomes, strict=True):
        if not 0.0 <= probability <= 1.0:
            raise ValueError("probabilities must be between 0 and 1")
        if outcome not in (0, 1):
            raise ValueError("outcomes must be binary")
        index = min(int(probability * bins), bins - 1)
        bucketed[index].append((probability, outcome))

    n = len(probabilities)
    error = 0.0
    for bucket in bucketed:
        if not bucket:
            continue
        mean_probability = sum(item[0] for item in bucket) / len(bucket)
        empirical_rate = sum(item[1] for item in bucket) / len(bucket)
        error += (len(bucket) / n) * abs(mean_probability - empirical_rate)
    return error


def expanding_walk_forward_splits(
    n_observations: int, *, minimum_train: int, test_size: int
) -> list[tuple[range, range]]:
    if minimum_train <= 0 or test_size <= 0:
        raise ValueError("minimum_train and test_size must be positive")
    if n_observations < minimum_train + test_size:
        return []

    splits: list[tuple[range, range]] = []
    train_end = minimum_train
    while train_end + test_size <= n_observations:
        splits.append((range(0, train_end), range(train_end, train_end + test_size)))
        train_end += test_size
    return splits
