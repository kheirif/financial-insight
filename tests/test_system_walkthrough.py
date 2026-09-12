"""Run the synthetic integration path as installed-package example clients do."""

import json
from pathlib import Path
import subprocess
import sys
import unittest


class SystemWalkthroughTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.project = Path(__file__).resolve().parents[1]
        result = subprocess.run(
            [sys.executable, "examples/system_walkthrough.py"],
            cwd=cls.project, capture_output=True, text=True, check=True,
        )
        cls.output = result.stdout
        cls.report = json.loads(result.stdout)

    def test_replay_preserves_denial_and_correction_before_confirmation(self) -> None:
        timeline = self.report["timeline"]
        self.assertEqual(
            [row["latest_status"] for row in timeline],
            ["reported", "denied", "reported", "confirmed"],
        )
        self.assertEqual(
            [row["latest_relation"] for row in timeline],
            [None, "denial", "correction", "confirmation"],
        )
        self.assertEqual([row["visible_evidence_count"] for row in timeline], [1, 3, 4, 5])
        self.assertNotIn("event-confirmation", timeline[2]["visible_event_ids"])

    def test_forecasts_are_separate_horizon_fixtures_with_persisted_evidence(self) -> None:
        self.assertTrue(self.report["fixture_only"])
        evidence_ids = {row["evidence_id"] for row in self.report["evidence"]}
        horizons = {}
        for forecast in self.report["forecasts"]:
            horizons.setdefault(forecast["horizon"], []).append(forecast)
            self.assertTrue(set(forecast["evidence_ids"]).issubset(evidence_ids))
            self.assertEqual(forecast["ticker"], "SYNTHETIC_CHIPCO")
            self.assertEqual(forecast["model_version"], self.report["provenance"]["model_version"])
        self.assertEqual(
            set(horizons),
            {"market_1d_5d", "tactical_1w_12w", "fundamental_1q_8q", "structural_2y_5y"},
        )
        for forecasts in horizons.values():
            self.assertEqual(len(forecasts), 3)
            self.assertAlmostEqual(sum(row["scenario_probability"] for row in forecasts), 1.0)

    def test_optimized_execution_replays_identically_with_checks_enabled(self) -> None:
        result = subprocess.run(
            [sys.executable, "-O", "examples/system_walkthrough.py"],
            cwd=self.project, capture_output=True, text=True, check=True,
        )
        self.assertEqual(result.stdout, self.output)

    def test_later_notices_and_statistical_revisions_remain_outside_earlier_forecasts(self) -> None:
        public_documents = self.report["public_document_replay"]
        self.assertEqual(len(public_documents), 4)
        self.assertEqual(
            {row["declaration"]["source_type"] for row in public_documents},
            {"regulator", "government"},
        )
        self.assertEqual(
            [row["declaration"]["effective_date"] for row in public_documents],
            ["2026-02-01", "2025-12-31", None, None],
        )
        self.assertEqual(
            [row["declaration"]["document_version"] for row in public_documents],
            [1, 1, 1, 2],
        )
        later_ids = {row["evidence_id"] for row in public_documents}
        for forecast in self.report["forecasts"]:
            self.assertTrue(later_ids.isdisjoint(forecast["evidence_ids"]))
        self.assertEqual(self.report["counts"]["sources"], 6)
        self.assertEqual(self.report["counts"]["evidence"], 13)
        self.assertEqual(self.report["ledger_as_of"], "2026-01-01T22:00:00+00:00")

    def test_news_requires_explicit_syndication_and_remains_outside_earlier_forecasts(self) -> None:
        news = self.report["news_replay"]
        self.assertEqual(len(news), 4)
        for row in news:
            self.assertIsNone(row["canonical_url"])
            self.assertTrue(row["provider_record_id"])
            self.assertEqual(row["evidence_status"], "reported")
        relation = self.report["news_syndication"]
        self.assertEqual(relation["relation_type"], "declared_syndication")
        self.assertEqual(relation["basis_evidence_id"], news[3]["evidence_id"])
        self.assertEqual(relation["available_to_model_at"], "2026-01-01T22:00:00+00:00")
        news_ids = {row["evidence_id"] for row in news}
        for forecast in self.report["forecasts"]:
            self.assertTrue(news_ids.isdisjoint(forecast["evidence_ids"]))


if __name__ == "__main__":
    unittest.main()
