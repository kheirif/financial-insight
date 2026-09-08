from __future__ import annotations

from collections.abc import Iterable


def update_probability(prior: float, likelihood_ratio: float) -> float:
    """Update a binary-event prior with an evidence likelihood ratio."""
    if not 0.0 <= prior <= 1.0:
        raise ValueError("prior must be between 0 and 1")
    if likelihood_ratio < 0.0:
        raise ValueError("likelihood_ratio must not be negative")
    if prior == 0.0:
        return 0.0
    if prior == 1.0:
        return 1.0
    prior_odds = prior / (1.0 - prior)
    posterior_odds = prior_odds * likelihood_ratio
    return posterior_odds / (1.0 + posterior_odds)


def expected_value(probabilities: Iterable[float], outcomes: Iterable[float]) -> float:
    probability_list = list(probabilities)
    outcome_list = list(outcomes)
    if not probability_list or len(probability_list) != len(outcome_list):
        raise ValueError("probabilities and outcomes must be non-empty and aligned")
    if any(probability < 0.0 for probability in probability_list):
        raise ValueError("probabilities must not be negative")
    total = sum(probability_list)
    if abs(total - 1.0) > 1e-9:
        raise ValueError("probabilities must sum to 1.0")
    return sum(
        probability * outcome
        for probability, outcome in zip(probability_list, outcome_list, strict=True)
    )
