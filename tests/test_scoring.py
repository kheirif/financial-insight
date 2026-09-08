import unittest

from causal_investment_engine.scoring import (
    bayes_update,
    heuristic_materiality_score,
    normalize_scenario_probabilities,
    probability_weighted_outcome,
)
from causal_investment_engine.validation import (
    brier_score,
    expanding_walk_forward_splits,
)


class ScoringTests(unittest.TestCase):
    def test_bayes_update(self) -> None:
        self.assertAlmostEqual(bayes_update(0.5, 3.0), 0.75)

    def test_normalization(self) -> None:
        normalized = normalize_scenario_probabilities({"base": 6, "up": 2, "down": 2})
        self.assertAlmostEqual(sum(normalized.values()), 1.0)
        self.assertAlmostEqual(normalized["base"], 0.6)

    def test_probability_weighted_outcome(self) -> None:
        result = probability_weighted_outcome(
            {"base": 0.5, "up": 0.25, "down": 0.25},
            {"base": 0.0, "up": 20.0, "down": -10.0},
        )
        self.assertAlmostEqual(result, 2.5)

    def test_materiality_falls_when_priced_in(self) -> None:
        low_priced = heuristic_materiality_score(
            confidence=0.8, novelty=0.9, magnitude=0.7, exposure=0.6, priced_in=0.1
        )
        high_priced = heuristic_materiality_score(
            confidence=0.8, novelty=0.9, magnitude=0.7, exposure=0.6, priced_in=0.9
        )
        self.assertGreater(low_priced, high_priced)

    def test_brier_score(self) -> None:
        self.assertAlmostEqual(brier_score([0.8, 0.2], [1, 0]), 0.04)

    def test_walk_forward_splits(self) -> None:
        splits = expanding_walk_forward_splits(20, minimum_train=10, test_size=5)
        self.assertEqual(len(splits), 2)
        self.assertEqual(list(splits[0][1]), [10, 11, 12, 13, 14])


if __name__ == "__main__":
    unittest.main()
