"""Run synthetic review history through the installed public API."""

import json
from pathlib import Path
import subprocess
import sys
import unittest


class ReviewWalkthroughTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.project = Path(__file__).resolve().parents[1]
        result = subprocess.run(
            [sys.executable, "examples/research_reviews.py"], cwd=cls.project,
            capture_output=True, text=True, check=True,
        )
        cls.output = result.stdout
        cls.report = json.loads(result.stdout)

    def test_disagreement_and_adjudicated_abstention_preserve_explicit_basis(self) -> None:
        self.assertTrue(self.report["fixture_only"])
        self.assertEqual(self.report["counts"], {"sources": 1, "evidence": 5, "claims": 1, "reviews": 4, "reviewers": 3})
        reviews = self.report["reviews"]
        self.assertEqual([row["decision"] for row in reviews], ["accept", "reject", "abstain", "reject"])
        self.assertEqual(reviews[2]["role"], "adjudication")
        self.assertEqual(reviews[2]["basis_review_ids"], [reviews[0]["review_id"], reviews[1]["review_id"]])
        self.assertEqual(self.report["target"]["status"], "reported")
        for review in reviews:
            self.assertEqual(review["ontology_version"], self.report["ontology_version"])
            self.assertEqual(review["data_snapshot_id"], self.report["data_snapshot_id"])
            self.assertEqual(review["model_version"], "not_applicable_no_model")
            self.assertTrue(review["evidence_ids"])

    def test_pending_and_historical_reviews_change_only_at_their_availability(self) -> None:
        timeline = self.report["timeline"]
        self.assertEqual(timeline[0]["state"], "pending")
        self.assertEqual(timeline[0]["active_reviews"], [])
        self.assertEqual([len(row["active_reviews"]) for row in timeline], [0, 1, 2, 3, 3])
        earlier = {row["review_id"] for row in timeline[3]["active_reviews"]}
        later = {row["review_id"] for row in timeline[4]["active_reviews"]}
        self.assertIn("review-alex-accept", earlier)
        self.assertNotIn("review-alex-revised", earlier)
        self.assertNotIn("review-alex-accept", later)
        self.assertIn("review-alex-revised", later)
        self.assertEqual(self.report["reviews"][-1]["supersedes_review_id"], "review-alex-accept")

    def test_future_basis_rejection_leaves_no_partial_review(self) -> None:
        self.assertEqual(self.report["rejected_batch"], {
            "case": "future_review_basis", "error": "PointInTimeIntegrityError", "atomic": True,
        })
        self.assertFalse(any(row["review_id"].startswith(("rollback-", "rejected-")) for row in self.report["reviews"]))

    def test_optimized_execution_preserves_writes_and_checks(self) -> None:
        result = subprocess.run(
            [sys.executable, "-O", "examples/research_reviews.py"], cwd=self.project,
            capture_output=True, text=True, check=True,
        )
        self.assertEqual(result.stdout, self.output)


if __name__ == "__main__":
    unittest.main()
