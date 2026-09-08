from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import tempfile
import unittest

from financial_insight import (
    AppendDisposition,
    CausalEdgeRecord,
    ClaimStatus,
    EventRecord,
    EvidenceKind,
    EvidenceRecord,
    EvidenceRelationRecord,
    ForecastHorizon,
    ForecastRecord,
    ImmutableConflictError,
    PointInTimeViolation,
    RelationType,
    SQLiteRepository,
    ScenarioRecord,
)
from financial_insight.repository import RepositoryError


BASE = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)


def evidence(
    evidence_id: str,
    *,
    uri: str | None = None,
    body: str | None = None,
    available_minutes: int = 2,
    parent: str | None = None,
    status: ClaimStatus = ClaimStatus.REPORTED,
) -> EvidenceRecord:
    published = BASE
    retrieved = BASE + timedelta(minutes=max(1, available_minutes - 1))
    available = BASE + timedelta(minutes=available_minutes)
    return EvidenceRecord.from_content(
        evidence_id=evidence_id,
        source_uri=uri or f"https://example.test/{evidence_id}",
        source_name="Example Wire",
        title=f"Title {evidence_id}",
        body=body or f"Body {evidence_id}",
        kind=EvidenceKind.NEWS,
        claim_status=status,
        first_published_at=published,
        last_updated_at=published,
        retrieved_at=retrieved,
        available_to_model_at=available,
        parent_evidence_id=parent,
    )


def event(event_id: str = "event-1") -> EventRecord:
    return EventRecord(
        event_id=event_id,
        event_type="technology_milestone",
        summary="A material technology milestone was reported.",
        occurred_at=BASE,
        created_at=BASE + timedelta(minutes=1),
        available_to_model_at=BASE + timedelta(minutes=1),
    )


class RepositoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_directory = tempfile.TemporaryDirectory()
        self.database = Path(self.temp_directory.name) / "research.sqlite3"
        self.repository = SQLiteRepository(self.database)

    def tearDown(self) -> None:
        self.repository.close()
        self.temp_directory.cleanup()

    def test_append_and_get_evidence(self) -> None:
        record = evidence("e1")
        result = self.repository.append_evidence(record)
        self.assertEqual(result.disposition, AppendDisposition.INSERTED)
        self.assertEqual(self.repository.get_evidence("e1"), record)

    def test_as_of_query_excludes_future_evidence(self) -> None:
        self.repository.append_evidence(evidence("early", available_minutes=2))
        self.repository.append_evidence(evidence("future", available_minutes=20))
        visible = self.repository.list_evidence_as_of(BASE + timedelta(minutes=10))
        self.assertEqual([item.evidence_id for item in visible], ["early"])

    def test_as_of_query_includes_boundary(self) -> None:
        self.repository.append_evidence(evidence("e1", available_minutes=2))
        visible = self.repository.list_evidence_as_of(BASE + timedelta(minutes=2))
        self.assertEqual([item.evidence_id for item in visible], ["e1"])

    def test_get_evidence_respects_as_of(self) -> None:
        self.repository.append_evidence(evidence("e1", available_minutes=5))
        self.assertIsNone(
            self.repository.get_evidence("e1", as_of=BASE + timedelta(minutes=4))
        )
        self.assertIsNotNone(
            self.repository.get_evidence("e1", as_of=BASE + timedelta(minutes=5))
        )

    def test_identical_id_is_idempotent(self) -> None:
        record = evidence("e1")
        self.repository.append_evidence(record)
        result = self.repository.append_evidence(record)
        self.assertEqual(result.disposition, AppendDisposition.EXISTING_IDENTICAL)

    def test_reused_id_with_changed_payload_conflicts(self) -> None:
        self.repository.append_evidence(evidence("e1", body="One"))
        with self.assertRaises(ImmutableConflictError):
            self.repository.append_evidence(evidence("e1", body="Two"))

    def test_same_source_and_content_is_deterministic_duplicate(self) -> None:
        first = evidence("e1", uri="https://example.test/story", body="Same")
        second = EvidenceRecord.from_content(
            evidence_id="e2",
            source_uri=first.source_uri,
            source_name=first.source_name,
            title=first.title,
            body=first.body,
            kind=first.kind,
            claim_status=first.claim_status,
            first_published_at=first.first_published_at,
            last_updated_at=first.last_updated_at,
            retrieved_at=first.retrieved_at,
            available_to_model_at=first.available_to_model_at,
        )
        self.repository.append_evidence(first)
        result = self.repository.append_evidence(second)
        self.assertEqual(result.disposition, AppendDisposition.EXISTING_DUPLICATE)
        self.assertEqual(result.record_id, "e1")
        self.assertIsNone(self.repository.get_evidence("e2"))

    def test_same_content_from_different_sources_is_preserved(self) -> None:
        first = evidence("e1", uri="https://one.test/story", body="Same")
        second = EvidenceRecord.from_content(
            evidence_id="e2",
            source_uri="https://two.test/story",
            source_name="Second Wire",
            title=first.title,
            body=first.body,
            kind=first.kind,
            claim_status=first.claim_status,
            first_published_at=first.first_published_at,
            last_updated_at=first.last_updated_at,
            retrieved_at=first.retrieved_at,
            available_to_model_at=first.available_to_model_at,
        )
        self.repository.append_evidence(first)
        result = self.repository.append_evidence(second)
        self.assertEqual(result.disposition, AppendDisposition.INSERTED)

    def test_correction_preserves_original_and_corrected_versions(self) -> None:
        original = evidence("v1", uri="https://example.test/story", body="Original")
        corrected = evidence(
            "v2",
            uri="https://example.test/story",
            body="Corrected",
            available_minutes=10,
            parent="v1",
            status=ClaimStatus.CORROBORATED,
        )
        self.repository.append_evidence(original)
        self.repository.append_evidence(corrected)
        self.repository.append_relation(
            EvidenceRelationRecord(
                relation_id="r1",
                from_evidence_id="v2",
                to_evidence_id="v1",
                relation_type=RelationType.CORRECTS,
                created_at=BASE + timedelta(minutes=9),
                available_to_model_at=BASE + timedelta(minutes=10),
            )
        )
        self.assertIsNotNone(self.repository.get_evidence("v1"))
        self.assertIsNotNone(self.repository.get_evidence("v2"))
        self.assertEqual(
            [
                item.evidence_id
                for item in self.repository.lineage_as_of(
                    "v2", BASE + timedelta(minutes=11)
                )
            ],
            ["v1", "v2"],
        )

    def test_denial_does_not_delete_reported_claim(self) -> None:
        reported = evidence("reported", body="Claim reported")
        denial = evidence(
            "denial",
            body="Claim denied",
            available_minutes=15,
            status=ClaimStatus.DENIED,
        )
        self.repository.append_evidence(reported)
        self.repository.append_evidence(denial)
        self.repository.append_relation(
            EvidenceRelationRecord(
                relation_id="deny-1",
                from_evidence_id="denial",
                to_evidence_id="reported",
                relation_type=RelationType.DENIES,
                created_at=BASE + timedelta(minutes=14),
                available_to_model_at=BASE + timedelta(minutes=15),
            )
        )
        self.assertEqual(
            self.repository.get_evidence("reported").claim_status,
            ClaimStatus.REPORTED,
        )
        self.assertEqual(
            self.repository.get_evidence("denial").claim_status,
            ClaimStatus.DENIED,
        )

    def test_lineage_hides_future_relation_and_version(self) -> None:
        self.repository.append_evidence(evidence("v1", available_minutes=2))
        self.repository.append_evidence(evidence("v2", available_minutes=20))
        self.repository.append_relation(
            EvidenceRelationRecord(
                relation_id="r1",
                from_evidence_id="v2",
                to_evidence_id="v1",
                relation_type=RelationType.CORRECTS,
                created_at=BASE + timedelta(minutes=20),
                available_to_model_at=BASE + timedelta(minutes=20),
            )
        )
        visible = self.repository.lineage_as_of("v1", BASE + timedelta(minutes=10))
        self.assertEqual([item.evidence_id for item in visible], ["v1"])

    def test_relation_cannot_predate_evidence(self) -> None:
        self.repository.append_evidence(evidence("v1", available_minutes=2))
        self.repository.append_evidence(evidence("v2", available_minutes=20))
        with self.assertRaises(PointInTimeViolation):
            self.repository.append_relation(
                EvidenceRelationRecord(
                    relation_id="r1",
                    from_evidence_id="v2",
                    to_evidence_id="v1",
                    relation_type=RelationType.CORRECTS,
                    created_at=BASE + timedelta(minutes=9),
                    available_to_model_at=BASE + timedelta(minutes=10),
                )
            )

    def test_database_trigger_rejects_evidence_update(self) -> None:
        self.repository.append_evidence(evidence("e1"))
        external = sqlite3.connect(self.database)
        try:
            with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                external.execute(
                    "UPDATE evidence SET title = 'Changed' WHERE evidence_id = 'e1'"
                )
        finally:
            external.close()

    def test_database_trigger_rejects_evidence_delete(self) -> None:
        self.repository.append_evidence(evidence("e1"))
        external = sqlite3.connect(self.database)
        try:
            with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                external.execute("DELETE FROM evidence WHERE evidence_id = 'e1'")
        finally:
            external.close()

    def test_event_attachment_is_point_in_time(self) -> None:
        self.repository.append_event(event())
        self.repository.append_evidence(evidence("e1", available_minutes=10))
        with self.assertRaises(PointInTimeViolation):
            self.repository.attach_evidence(
                event_id="event-1",
                evidence_id="e1",
                role="primary",
                attached_at=BASE + timedelta(minutes=5),
            )

    def test_event_scoped_read_obeys_attachment_time(self) -> None:
        self.repository.append_event(event())
        self.repository.append_evidence(evidence("e1", available_minutes=2))
        self.repository.attach_evidence(
            event_id="event-1",
            evidence_id="e1",
            role="primary",
            attached_at=BASE + timedelta(minutes=8),
        )
        before = self.repository.list_evidence_as_of(
            BASE + timedelta(minutes=7),
            event_id="event-1",
        )
        after = self.repository.list_evidence_as_of(
            BASE + timedelta(minutes=8),
            event_id="event-1",
        )
        self.assertEqual(before, [])
        self.assertEqual([item.evidence_id for item in after], ["e1"])

    def test_causal_edge_requires_available_evidence(self) -> None:
        self.repository.append_evidence(evidence("future", available_minutes=20))
        with self.assertRaises(PointInTimeViolation):
            self.repository.append_causal_edge(
                CausalEdgeRecord(
                    edge_id="edge",
                    source_node="A",
                    target_node="B",
                    sign=-1,
                    lag_min_days=1,
                    lag_max_days=30,
                    prior_probability=0.3,
                    posterior_probability=0.4,
                    mechanism="A constrains B",
                    falsifiers=("B grows despite A",),
                    evidence_ids=("future",),
                    created_at=BASE + timedelta(minutes=10),
                    available_to_model_at=BASE + timedelta(minutes=10),
                )
            )

    def test_forecast_rejects_future_evidence(self) -> None:
        self.repository.append_event(event())
        self.repository.append_evidence(evidence("early", available_minutes=2))
        self.repository.append_evidence(evidence("future", available_minutes=20))
        with self.assertRaises(PointInTimeViolation):
            self.repository.append_forecast(
                ForecastRecord(
                    forecast_id="f1",
                    event_id="event-1",
                    horizon=ForecastHorizon.TACTICAL,
                    as_of=BASE + timedelta(minutes=10),
                    thesis="The event changes expected demand.",
                    outcome_definition="Issuer outperforms its sector.",
                    probability=0.6,
                    evidence_ids=("early", "future"),
                    created_at=BASE + timedelta(minutes=11),
                    available_to_model_at=BASE + timedelta(minutes=11),
                )
            )

    def test_forecast_and_scenarios_round_trip(self) -> None:
        self.repository.append_event(event())
        self.repository.append_evidence(evidence("e1", available_minutes=2))
        forecast = ForecastRecord(
            forecast_id="f1",
            event_id="event-1",
            horizon=ForecastHorizon.TACTICAL,
            as_of=BASE + timedelta(minutes=10),
            thesis="The event changes expected demand.",
            outcome_definition="Issuer outperforms its sector.",
            probability=0.6,
            evidence_ids=("e1",),
            created_at=BASE + timedelta(minutes=11),
            available_to_model_at=BASE + timedelta(minutes=11),
        )
        self.repository.append_forecast(forecast)
        for identifier, name, probability in (
            ("s-base", "Base", 0.6),
            ("s-up", "Upside", 0.25),
            ("s-down", "Downside", 0.15),
        ):
            self.repository.append_scenario(
                ScenarioRecord(
                    scenario_id=identifier,
                    forecast_id="f1",
                    name=name,
                    probability=probability,
                    assumptions_json="{}",
                    outcomes_json="{}",
                    evidence_ids=("e1",),
                    created_at=BASE + timedelta(minutes=12),
                    available_to_model_at=BASE + timedelta(minutes=12),
                )
            )
        self.repository.validate_scenario_probabilities("f1")
        self.assertEqual(len(self.repository.list_scenarios("f1")), 3)

    def test_invalid_scenario_probability_total_is_rejected(self) -> None:
        self.repository.append_event(event())
        self.repository.append_evidence(evidence("e1", available_minutes=2))
        self.repository.append_forecast(
            ForecastRecord(
                forecast_id="f1",
                event_id="event-1",
                horizon=ForecastHorizon.TACTICAL,
                as_of=BASE + timedelta(minutes=10),
                thesis="Thesis",
                outcome_definition="Outcome",
                probability=0.5,
                evidence_ids=("e1",),
                created_at=BASE + timedelta(minutes=11),
                available_to_model_at=BASE + timedelta(minutes=11),
            )
        )
        self.repository.append_scenario(
            ScenarioRecord(
                scenario_id="s1",
                forecast_id="f1",
                name="Only",
                probability=0.8,
                assumptions_json="{}",
                outcomes_json="{}",
                evidence_ids=(),
                created_at=BASE + timedelta(minutes=12),
                available_to_model_at=BASE + timedelta(minutes=12),
            )
        )
        with self.assertRaisesRegex(RepositoryError, "sum to 1.0"):
            self.repository.validate_scenario_probabilities("f1")

    def test_data_persists_after_reopen(self) -> None:
        self.repository.append_evidence(evidence("e1"))
        self.repository.close()
        self.repository = SQLiteRepository(self.database)
        self.assertIsNotNone(self.repository.get_evidence("e1"))


if __name__ == "__main__":
    unittest.main()
