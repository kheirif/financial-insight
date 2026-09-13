"""Exercise the synthetic entity/mention replay as an example client."""

import json
from pathlib import Path
import subprocess
import sys
import unittest


class EntityWalkthroughTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.project = Path(__file__).resolve().parents[1]
        result = subprocess.run(
            [sys.executable, "examples/entity_resolution.py"], cwd=cls.project,
            capture_output=True, text=True, check=True,
        )
        cls.output = result.stdout
        cls.report = json.loads(result.stdout)

    def test_explicit_ambiguity_and_resolution_preserve_evidence_and_history(self) -> None:
        self.assertTrue(self.report["fixture_only"])
        self.assertEqual(self.report["counts"], {
            "sources": 1, "evidence": 6, "claims": 1,
            "entity_versions": 4, "entities": 2, "claim_mentions": 3,
        })
        timeline = self.report["mention_timeline"]
        self.assertEqual([row["status"] for row in timeline], ["unresolved", "ambiguous", "resolved"])
        self.assertEqual([len(row["entity_version_ids"]) for row in timeline], [0, 2, 1])
        self.assertEqual(timeline[-1]["basis_evidence_ids"], ["synthetic-entity-evidence:clarification"])
        self.assertEqual(timeline[-1]["as_of"], "2026-01-01T12:10:00+00:00")
        self.assertEqual(self.report["claim_mentions"][0]["span"]["quote"], "ACME")

    def test_renames_and_disables_change_candidates_without_retargeting_claims(self) -> None:
        candidates = self.report["candidate_timeline"]
        self.assertEqual([len(row["entity_version_ids"]) for row in candidates], [0, 2, 2, 1])
        self.assertEqual(candidates[-1]["entity_version_ids"], ["synthetic-alpha-v2"])
        resolved = self.report["claim_mentions"][-1]
        self.assertEqual(resolved["entity_version_ids"], ["synthetic-alpha-v1"])
        versions = {row["entity_version_id"]: row for row in self.report["entity_versions"]}
        self.assertEqual(versions["synthetic-alpha-v1"]["canonical_name"], "Synthetic Alpha Chip")
        self.assertEqual(versions["synthetic-alpha-v2"]["canonical_name"], "Alpha Packaging Systems")
        self.assertFalse(versions["synthetic-beta-v2"]["enabled"])
        for mention in self.report["claim_mentions"]:
            self.assertEqual(mention["ontology_version"], self.report["ontology_version"])
            self.assertEqual(mention["data_snapshot_id"], self.report["data_snapshot_id"])
            self.assertTrue(mention["basis_evidence_ids"])

    def test_future_basis_batch_rolls_back_without_a_new_active_decision(self) -> None:
        self.assertEqual(self.report["rejected_batch"], {
            "case": "future_basis_evidence", "error": "PointInTimeIntegrityError", "atomic": True,
        })
        self.assertEqual([row["mention_id"] for row in self.report["claim_mentions"]],
                         ["mention-unresolved", "mention-ambiguous", "mention-resolved"])

    def test_optimized_execution_preserves_writes_and_checks(self) -> None:
        result = subprocess.run(
            [sys.executable, "-O", "examples/entity_resolution.py"], cwd=self.project,
            capture_output=True, text=True, check=True,
        )
        self.assertEqual(result.stdout, self.output)


if __name__ == "__main__":
    unittest.main()
