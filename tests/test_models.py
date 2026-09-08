from datetime import datetime, timedelta, timezone
import unittest

from financial_insight.models import (
    CausalEdgeRecord,
    ClaimStatus,
    EvidenceKind,
    EvidenceRecord,
    ForecastHorizon,
    ForecastRecord,
    ScenarioRecord,
    compute_content_hash,
)


BASE = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)


class ModelTests(unittest.TestCase):
    def test_content_hash_normalizes_whitespace(self) -> None:
        self.assertEqual(
            compute_content_hash(" A  title ", "body\ntext"),
            compute_content_hash("A title", "body text"),
        )

    def test_content_hash_changes_with_content(self) -> None:
        self.assertNotEqual(
            compute_content_hash("Title", "Version one"),
            compute_content_hash("Title", "Version two"),
        )

    def test_evidence_rejects_naive_timestamp(self) -> None:
        with self.assertRaisesRegex(ValueError, "timezone-aware"):
            EvidenceRecord.from_content(
                evidence_id="e1",
                source_uri="https://example.test/1",
                source_name="Example",
                title="Title",
                body="Body",
                kind=EvidenceKind.NEWS,
                claim_status=ClaimStatus.REPORTED,
                first_published_at=datetime(2026, 1, 1),
                last_updated_at=BASE,
                retrieved_at=BASE,
                available_to_model_at=BASE,
            )

    def test_evidence_rejects_timestamp_reversal(self) -> None:
        with self.assertRaisesRegex(ValueError, "timestamps must satisfy"):
            EvidenceRecord.from_content(
                evidence_id="e1",
                source_uri="https://example.test/1",
                source_name="Example",
                title="Title",
                body="Body",
                kind=EvidenceKind.NEWS,
                claim_status=ClaimStatus.REPORTED,
                first_published_at=BASE,
                last_updated_at=BASE,
                retrieved_at=BASE + timedelta(minutes=2),
                available_to_model_at=BASE + timedelta(minutes=1),
            )

    def test_metadata_is_canonical(self) -> None:
        item = EvidenceRecord.from_content(
            evidence_id="e1",
            source_uri="https://example.test/1",
            source_name="Example",
            title="Title",
            body="Body",
            kind=EvidenceKind.NEWS,
            claim_status=ClaimStatus.REPORTED,
            first_published_at=BASE,
            last_updated_at=BASE,
            retrieved_at=BASE,
            available_to_model_at=BASE,
            metadata={"z": 1, "a": 2},
        )
        self.assertEqual(item.metadata_json, '{"a":2,"z":1}')

    def test_evidence_cannot_parent_itself(self) -> None:
        with self.assertRaisesRegex(ValueError, "own parent"):
            EvidenceRecord.from_content(
                evidence_id="e1",
                source_uri="https://example.test/1",
                source_name="Example",
                title="Title",
                body="Body",
                kind=EvidenceKind.NEWS,
                claim_status=ClaimStatus.REPORTED,
                first_published_at=BASE,
                last_updated_at=BASE,
                retrieved_at=BASE,
                available_to_model_at=BASE,
                parent_evidence_id="e1",
            )

    def test_causal_edge_requires_falsifier(self) -> None:
        with self.assertRaisesRegex(ValueError, "falsifier"):
            CausalEdgeRecord(
                edge_id="edge",
                source_node="A",
                target_node="B",
                sign=1,
                lag_min_days=1,
                lag_max_days=10,
                prior_probability=0.4,
                posterior_probability=0.5,
                mechanism="A changes B",
                falsifiers=(),
                evidence_ids=("e1",),
                created_at=BASE,
                available_to_model_at=BASE,
            )

    def test_causal_edge_requires_evidence(self) -> None:
        with self.assertRaisesRegex(ValueError, "supporting evidence"):
            CausalEdgeRecord(
                edge_id="edge",
                source_node="A",
                target_node="B",
                sign=1,
                lag_min_days=1,
                lag_max_days=10,
                prior_probability=0.4,
                posterior_probability=0.5,
                mechanism="A changes B",
                falsifiers=("B does not change",),
                evidence_ids=(),
                created_at=BASE,
                available_to_model_at=BASE,
            )

    def test_forecast_requires_valid_probability(self) -> None:
        with self.assertRaisesRegex(ValueError, "probability"):
            ForecastRecord(
                forecast_id="f1",
                event_id="event",
                horizon=ForecastHorizon.TACTICAL,
                as_of=BASE,
                thesis="Thesis",
                outcome_definition="Outcome",
                probability=1.1,
                evidence_ids=("e1",),
                created_at=BASE,
                available_to_model_at=BASE,
            )

    def test_scenario_json_must_be_object(self) -> None:
        with self.assertRaisesRegex(ValueError, "JSON object"):
            ScenarioRecord(
                scenario_id="s1",
                forecast_id="f1",
                name="Base",
                probability=1.0,
                assumptions_json="[]",
                outcomes_json="{}",
                evidence_ids=(),
                created_at=BASE,
                available_to_model_at=BASE,
            )


if __name__ == "__main__":
    unittest.main()
