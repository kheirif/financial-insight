from __future__ import annotations

from collections.abc import Iterable, Sequence
from math import isclose


def bayesian_update(
    prior_probability: float,
    likelihood_if_true: float,
    likelihood_if_false: float,
) -> float:
    """Return P(H|E) from a prior and two evidence likelihoods."""
    for name, value in (
        ("prior_probability", prior_probability),
        ("likelihood_if_true", likelihood_if_true),
        ("likelihood_if_false", likelihood_if_false),
    ):
        if not 0.0 <= value <= 1.0:
            raise ValueError(f"{name} must be between 0 and 1")
    numerator = likelihood_if_true * prior_probability
    denominator = numerator + likelihood_if_false * (1.0 - prior_probability)
    if denominator == 0.0:
        raise ValueError("evidence has zero probability under both hypotheses")
    return numerator / denominator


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


def expected_value(weighted_outcomes: Iterable[tuple[float, float]]) -> float:
    pairs = list(weighted_outcomes)
    if not pairs:
        raise ValueError("weighted_outcomes cannot be empty")
    probability_sum = sum(probability for probability, _ in pairs)
    if not isclose(probability_sum, 1.0, abs_tol=1e-9):
        raise ValueError("probabilities must sum to 1")
    if any(not 0.0 <= probability <= 1.0 for probability, _ in pairs):
        raise ValueError("probabilities must be between 0 and 1")
    return sum(probability * outcome for probability, outcome in pairs)
