from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from financial_insight.evaluation import (
    assert_available_by,
    bayes_update,
    brier_score,
    normalize_probabilities,
    scenario_weighted_value,
    walk_forward_splits,
)


BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)


class BayesianUpdateTests(unittest.TestCase):
    def test_supportive_evidence_raises_probability(self) -> None:
        posterior = bayes_update(0.25, 0.8, 0.2)
        self.assertGreater(posterior, 0.25)
        self.assertAlmostEqual(posterior, 4 / 7)

    def test_uninformative_evidence_preserves_prior(self) -> None:
        self.assertAlmostEqual(bayes_update(0.4, 0.5, 0.5), 0.4)

    def test_zero_denominator_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            bayes_update(0.5, 0.0, 0.0)

    def test_invalid_probability_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            bayes_update(1.1, 0.5, 0.5)


class CalibrationTests(unittest.TestCase):
    def test_perfect_brier_score_is_zero(self) -> None:
        self.assertEqual(brier_score([0.0, 1.0], [0, 1]), 0.0)

    def test_brier_score_known_example(self) -> None:
        self.assertAlmostEqual(brier_score([0.25, 0.75], [0, 1]), 0.0625)

    def test_brier_lengths_must_match(self) -> None:
        with self.assertRaises(ValueError):
            brier_score([0.5], [0, 1])

    def test_brier_requires_observations(self) -> None:
        with self.assertRaises(ValueError):
            brier_score([], [])

    def test_brier_rejects_nonbinary_outcome(self) -> None:
        with self.assertRaises(ValueError):
            brier_score([0.5], [2])


class ScenarioTests(unittest.TestCase):
    def test_normalization(self) -> None:
        result = normalize_probabilities({"base": 2, "up": 1, "down": 1})
        self.assertEqual(result, {"base": 0.5, "up": 0.25, "down": 0.25})

    def test_normalization_rejects_zero_total(self) -> None:
        with self.assertRaises(ValueError):
            normalize_probabilities({"a": 0, "b": 0})

    def test_weighted_value(self) -> None:
        value = scenario_weighted_value(
            {"down": 0.2, "base": 0.5, "up": 0.3},
            {"down": 80, "base": 100, "up": 140},
        )
        self.assertAlmostEqual(value, 108.0)

    def test_weighted_value_requires_matching_names(self) -> None:
        with self.assertRaises(ValueError):
            scenario_weighted_value({"a": 1.0}, {"b": 1.0})

    def test_weighted_value_requires_normalized_distribution(self) -> None:
        with self.assertRaises(ValueError):
            scenario_weighted_value({"a": 0.6, "b": 0.6}, {"a": 1, "b": 2})


class WalkForwardTests(unittest.TestCase):
    def test_expanding_window_splits_are_ordered(self) -> None:
        splits = walk_forward_splits(
            20,
            minimum_train_size=8,
            validation_size=3,
            test_size=2,
        )
        self.assertGreater(len(splits), 1)
        for split in splits:
            self.assertLess(max(split.train), min(split.validation))
            self.assertLess(max(split.validation), min(split.test))

    def test_training_window_expands(self) -> None:
        splits = walk_forward_splits(
            20,
            minimum_train_size=8,
            validation_size=2,
            test_size=2,
            step_size=2,
        )
        self.assertEqual(len(splits[0].train), 8)
        self.assertEqual(len(splits[1].train), 10)

    def test_impossible_window_returns_empty(self) -> None:
        self.assertEqual(
            walk_forward_splits(
                10,
                minimum_train_size=8,
                validation_size=2,
                test_size=2,
            ),
            [],
        )

    def test_nonpositive_window_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            walk_forward_splits(
                10,
                minimum_train_size=0,
                validation_size=2,
                test_size=2,
            )


class PointInTimeGuardTests(unittest.TestCase):
    def test_all_evidence_before_cutoff_passes(self) -> None:
        assert_available_by([BASE, BASE + timedelta(hours=1)], BASE + timedelta(hours=2))

    def test_future_evidence_raises(self) -> None:
        with self.assertRaisesRegex(ValueError, "point-in-time leakage"):
            assert_available_by([BASE + timedelta(hours=3)], BASE + timedelta(hours=2))

    def test_naive_cutoff_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            assert_available_by([BASE], datetime(2026, 1, 1))


if __name__ == "__main__":
    unittest.main()
