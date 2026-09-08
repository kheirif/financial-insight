import unittest

from financial_insight.bayes import expected_value, update_probability


class BayesTests(unittest.TestCase):
    def test_likelihood_ratio_one_keeps_prior(self) -> None:
        self.assertAlmostEqual(update_probability(0.4, 1.0), 0.4)

    def test_positive_evidence_raises_probability(self) -> None:
        self.assertGreater(update_probability(0.4, 2.0), 0.4)

    def test_zero_and_one_priors_are_stable(self) -> None:
        self.assertEqual(update_probability(0.0, 100.0), 0.0)
        self.assertEqual(update_probability(1.0, 0.01), 1.0)

    def test_expected_value(self) -> None:
        self.assertAlmostEqual(expected_value([0.75, 0.25], [10.0, -10.0]), 5.0)

    def test_expected_value_requires_normalized_probabilities(self) -> None:
        with self.assertRaisesRegex(ValueError, "sum to 1.0"):
            expected_value([0.4, 0.4], [1.0, 2.0])


if __name__ == "__main__":
    unittest.main()
