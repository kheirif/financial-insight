from datetime import datetime, timedelta, timezone
import unittest

from financial_insight.evaluation import brier_score, walk_forward_splits


BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)


class EvaluationTests(unittest.TestCase):
    def test_brier_score_perfect(self) -> None:
        self.assertEqual(brier_score([0.0, 1.0], [0, 1]), 0.0)

    def test_brier_score_known_value(self) -> None:
        self.assertAlmostEqual(brier_score([0.25, 0.75], [0, 1]), 0.0625)

    def test_brier_score_rejects_misalignment(self) -> None:
        with self.assertRaisesRegex(ValueError, "equal length"):
            brier_score([0.2], [0, 1])

    def test_walk_forward_split_has_embargo(self) -> None:
        timestamps = [BASE + timedelta(days=index) for index in range(12)]
        splits = walk_forward_splits(
            timestamps,
            minimum_train_size=5,
            test_size=2,
            embargo_size=1,
        )
        self.assertEqual(splits[0].train_indices, (0, 1, 2, 3, 4))
        self.assertEqual(splits[0].test_indices, (6, 7))
        self.assertTrue(
            set(splits[0].train_indices).isdisjoint(splits[0].test_indices)
        )

    def test_walk_forward_rejects_unsorted_timestamps(self) -> None:
        with self.assertRaisesRegex(ValueError, "strictly increasing"):
            walk_forward_splits(
                [BASE + timedelta(days=1), BASE],
                minimum_train_size=1,
                test_size=1,
            )


if __name__ == "__main__":
    unittest.main()
