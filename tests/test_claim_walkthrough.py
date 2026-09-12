"""Exercise supplied claim extraction as an installed-package example client."""

import json
from pathlib import Path
import subprocess
import sys
import unittest


class ClaimWalkthroughTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.project = Path(__file__).resolve().parents[1]
        result = subprocess.run(
            [sys.executable, "examples/structured_claim_extraction.py"],
            cwd=cls.project, capture_output=True, text=True, check=True,
        )
        cls.output = result.stdout
        cls.report = json.loads(result.stdout)

    def test_labeled_lineage_remains_distinct_and_point_in_time(self) -> None:
        self.assertTrue(self.report["fixture_only"])
        self.assertEqual(self.report["counts"], {"sources": 1, "evidence": 4, "claims": 4, "claim_families": 1})
        timeline = self.report["timeline"]
        self.assertEqual([row["latest_status"] for row in timeline], ["reported", "denied", "reported", "confirmed"])
        self.assertEqual([row["latest_relation"] for row in timeline], [None, "denial", "correction", "confirmation"])
        self.assertEqual([len(row["visible_claim_ids_before"]) for row in timeline], [0, 1, 2, 3])
        self.assertEqual([len(row["visible_claim_ids"]) for row in timeline], [1, 2, 3, 4])
        self.assertEqual(self.report["ledger_as_of"], "2026-01-01T13:05:00+00:00")

    def test_every_label_retains_unicode_spans_and_extraction_provenance(self) -> None:
        claims = self.report["claims"]
        for claim in claims:
            self.assertEqual(claim["data_snapshot_id"], self.report["data_snapshot_id"])
            self.assertEqual(claim["extractor_version"], "manual-synthetic-labels-v1")
            self.assertEqual(claim["model_version"], "not_applicable_no_model")
            self.assertEqual(claim["prompt_version"], "not_applicable_no_prompt")
            self.assertEqual(claim["ontology_version"], "synthetic-claim-ontology-v1")
            self.assertEqual(claim["claim_type"], "capacity_qualification")
            span = claim["spans"][0]
            self.assertEqual(span["start"], len("🧪 Synthetic release — "))
            self.assertEqual(span["end"] - span["start"], len(span["quote"]))
            self.assertEqual(span["quote"], claim["statement"])
            self.assertEqual(claim["evidence_ids"], [span["evidence_id"]])
        self.assertIsNone(claims[0]["parent_claim_id"])
        self.assertEqual([claim["parent_claim_id"] for claim in claims[1:]],
                         [claim["claim_id"] for claim in claims[:-1]])

    def test_invalid_references_and_spans_do_not_leave_partial_claims(self) -> None:
        self.assertEqual(self.report["rejected_batches"], [
            {"case": "future_evidence", "error": "PointInTimeIntegrityError", "atomic": True},
            {"case": "mismatched_span", "error": "ReferentialIntegrityError", "atomic": True},
        ])
        self.assertTrue(all(not claim["claim_id"].startswith(("rollback-", "rejected-"))
                            for claim in self.report["claims"]))

    def test_optimized_execution_preserves_all_writes_and_checks(self) -> None:
        result = subprocess.run(
            [sys.executable, "-O", "examples/structured_claim_extraction.py"],
            cwd=self.project, capture_output=True, text=True, check=True,
        )
        self.assertEqual(result.stdout, self.output)


if __name__ == "__main__":
    unittest.main()
