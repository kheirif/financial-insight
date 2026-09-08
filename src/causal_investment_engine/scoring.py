from __future__ import annotations

from math import isfinite
from typing import Iterable, Mapping


def _validate_probability(name: str, value: float) -> None:
    if not 0.0 < value < 1.0:
        raise ValueError(f"{name} must be strictly between 0 and 1")


def bayes_update(prior: float, likelihood_ratio: float) -> float:
    """Update a prior probability using an evidence likelihood ratio.

    This function does not decide whether evidence is independent or whether the
    likelihood ratio is valid. Those are analyst/model-governance responsibilities.
    """

    _validate_probability("prior", prior)
    if likelihood_ratio <= 0.0 or not isfinite(likelihood_ratio):
        raise ValueError("likelihood_ratio must be finite and positive")
    prior_odds = prior / (1.0 - prior)
    posterior_odds = prior_odds * likelihood_ratio
    return posterior_odds / (1.0 + posterior_odds)


def combine_likelihood_ratios(prior: float, likelihood_ratios: Iterable[float]) -> float:
    """Sequentially apply likelihood ratios.

    Only use this multiplication when dependence between evidence items has been
    addressed. Correlated articles must not be counted as independent evidence.
    """

    posterior = prior
    for likelihood_ratio in likelihood_ratios:
        posterior = bayes_update(posterior, likelihood_ratio)
    return posterior


def normalize_scenario_probabilities(raw: Mapping[str, float]) -> dict[str, float]:
    if not raw:
        raise ValueError("at least one scenario is required")
    if any(value < 0 or not isfinite(value) for value in raw.values()):
        raise ValueError("scenario weights must be finite and non-negative")
    total = sum(raw.values())
    if total <= 0:
        raise ValueError("scenario weights must sum to a positive number")
    return {name: value / total for name, value in raw.items()}


def probability_weighted_outcome(
    probabilities: Mapping[str, float], outcomes: Mapping[str, float]
) -> float:
    missing = set(probabilities) ^ set(outcomes)
    if missing:
        raise ValueError(f"scenario keys do not match: {sorted(missing)}")
    normalized = normalize_scenario_probabilities(probabilities)
    return sum(normalized[name] * outcomes[name] for name in normalized)


def heuristic_materiality_score(
    *,
    confidence: float,
    novelty: float,
    magnitude: float,
    exposure: float,
    priced_in: float,
) -> float:
    """A transparent triage score, not an expected-return model.

    The score is useful for ranking which events deserve analyst attention. It must
    never be presented as a causal estimate or calibrated probability.
    """

    values = {
        "confidence": confidence,
        "novelty": novelty,
        "magnitude": magnitude,
        "exposure": exposure,
        "priced_in": priced_in,
    }
    for name, value in values.items():
        if not 0.0 <= value <= 1.0:
            raise ValueError(f"{name} must be between 0 and 1")
    return confidence * novelty * magnitude * exposure * (1.0 - priced_in)
