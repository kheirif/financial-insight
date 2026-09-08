import unittest

from causal_investment_engine import bayesian_update, brier_score, expected_value


class ScoringTests(unittest.TestCase):
    def test_bayesian_update(self) -> None:
        posterior = bayesian_update(0.2, 0.8, 0.1)
        self.assertAlmostEqual(posterior, 2 / 3)

    def test_bayesian_update_rejects_invalid_probability(self) -> None:
        with self.assertRaises(ValueError):
            bayesian_update(-0.1, 0.8, 0.1)

    def test_bayesian_update_rejects_impossible_evidence(self) -> None:
        with self.assertRaises(ValueError):
            bayesian_update(0.5, 0.0, 0.0)

    def test_brier_score(self) -> None:
        self.assertAlmostEqual(brier_score([0.8, 0.2], [1, 0]), 0.04)

    def test_brier_requires_binary_outcomes(self) -> None:
        with self.assertRaises(ValueError):
            brier_score([0.5], [2])

    def test_expected_value(self) -> None:
        self.assertAlmostEqual(
            expected_value([(0.6, -0.05), (0.3, -0.2), (0.1, 0.1)]),
            -0.08,
        )

    def test_expected_value_requires_normalized_weights(self) -> None:
        with self.assertRaises(ValueError):
            expected_value([(0.8, 1.0), (0.8, -1.0)])


if __name__ == "__main__":
    unittest.main()
