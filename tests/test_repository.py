import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from causal_investment_engine import (
    AppendOnlyViolation,
    CausalEdge,
    Event,
    EvidenceLink,
    EvidenceRelation,
    EvidenceStatus,
    Forecast,
    FutureEvidenceError,
    SQLiteRepository,
    Scenario,
    ScenarioSet,
)
from causal_investment_engine.repository import RepositoryError
from tests.factories import BASE, evidence


class RepositoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.repository = SQLiteRepository()

    def tearDown(self) -> None:
        self.repository.close()

    def test_schema_version(self) -> None:
        self.assertEqual(self.repository.schema_version, 1)

    def test_point_in_time_query_excludes_future_evidence(self) -> None:
        early = evidence(title="early", body="early", available_offset_minutes=3)
        late = evidence(
            source_uri="https://example.test/late",
            title="late",
            body="late",
            available_offset_minutes=120,
        )
        self.repository.add_evidence(early)
        self.repository.add_evidence(late)
        view = self.repository.list_evidence_as_of(BASE + timedelta(minutes=30))
        self.assertEqual([item.evidence_id for item in view], [early.evidence_id])

    def test_duplicate_insert_is_idempotent(self) -> None:
        item = evidence()
        first, inserted_first = self.repository.add_evidence(item)
        second, inserted_second = self.repository.add_evidence(item)
        self.assertTrue(inserted_first)
        self.assertFalse(inserted_second)
        self.assertEqual(first.evidence_id, second.evidence_id)

    def test_same_content_from_different_sources_is_preserved(self) -> None:
        first = evidence(source_uri="https://example.test/a")
        second = evidence(source_uri="https://example.test/b")
        self.repository.add_evidence(first)
        self.repository.add_evidence(second)
        self.assertEqual(
            len(self.repository.list_evidence_as_of(BASE + timedelta(hours=1))), 2
        )

    def test_correction_preserves_original_version(self) -> None:
        original = evidence(title="Initial", body="Initial claim")
        corrected = evidence(
            title="Corrected",
            body="Corrected claim",
            status=EvidenceStatus.CORROBORATED,
            available_offset_minutes=20,
        )
        self.repository.add_evidence(original)
        self.repository.add_evidence(corrected)
        link = EvidenceLink(
            source_evidence_id=corrected.evidence_id,
            target_evidence_id=original.evidence_id,
            relation=EvidenceRelation.CORRECTS,
            rationale="Publisher corrected the technical milestone.",
            created_at=BASE + timedelta(minutes=20),
        )
        self.repository.add_evidence_link(link)
        self.assertIsNotNone(self.repository.get_evidence(original.evidence_id))
        self.assertIsNotNone(self.repository.get_evidence(corrected.evidence_id))
        self.assertEqual(len(self.repository.list_evidence_links(original.evidence_id)), 1)

    def test_denial_does_not_delete_report(self) -> None:
        report = evidence(title="Report", body="A claim was reported.")
        denial = evidence(
            source_uri="https://example.test/denial",
            title="Denial",
            body="The company denied the claim.",
            status=EvidenceStatus.DENIED,
            available_offset_minutes=40,
        )
        self.repository.add_evidence(report)
        self.repository.add_evidence(denial)
        self.repository.add_evidence_link(
            EvidenceLink(
                source_evidence_id=denial.evidence_id,
                target_evidence_id=report.evidence_id,
                relation=EvidenceRelation.DENIES,
                rationale="Named company issued a denial.",
                created_at=BASE + timedelta(minutes=40),
            )
        )
        historical = self.repository.list_evidence_as_of(BASE + timedelta(minutes=10))
        current = self.repository.list_evidence_as_of(BASE + timedelta(hours=1))
        self.assertEqual([x.evidence_id for x in historical], [report.evidence_id])
        self.assertEqual(len(current), 2)

    def test_update_rejected_by_database_trigger(self) -> None:
        item = evidence()
        self.repository.add_evidence(item)
        with self.assertRaises(AppendOnlyViolation):
            self.repository._execute_unsafe_for_test(
                "UPDATE evidence SET title = 'changed' WHERE evidence_id = ?",
                (item.evidence_id,),
            )

    def test_delete_rejected_by_database_trigger(self) -> None:
        item = evidence()
        self.repository.add_evidence(item)
        with self.assertRaises(AppendOnlyViolation):
            self.repository._execute_unsafe_for_test(
                "DELETE FROM evidence WHERE evidence_id = ?",
                (item.evidence_id,),
            )

    def test_link_requires_existing_evidence(self) -> None:
        item = evidence()
        self.repository.add_evidence(item)
        with self.assertRaises(RepositoryError):
            self.repository.add_evidence_link(
                EvidenceLink(
                    source_evidence_id=item.evidence_id,
                    target_evidence_id="missing",
                    relation=EvidenceRelation.CONFIRMS,
                    rationale="not possible",
                    created_at=BASE,
                )
            )

    def test_event_rejects_future_evidence(self) -> None:
        item = evidence(available_offset_minutes=120)
        self.repository.add_evidence(item)
        event = Event(
            event_type="technology_milestone",
            summary="Prototype reported",
            occurred_at=BASE,
            detected_at=BASE + timedelta(minutes=1),
            as_of=BASE + timedelta(minutes=30),
            evidence_ids=(item.evidence_id,),
        )
        with self.assertRaises(FutureEvidenceError):
            self.repository.add_event(event)

    def test_causal_edge_rejects_future_evidence(self) -> None:
        item = evidence(available_offset_minutes=120)
        self.repository.add_evidence(item)
        edge = CausalEdge(
            source_node="domestic_tool_availability",
            target_node="foreign_equipment_revenue",
            mechanism="Qualified domestic tools substitute for imported tools.",
            sign=-1,
            lag_min_days=180,
            lag_max_days=1095,
            prior_probability=0.25,
            posterior_probability=0.35,
            as_of=BASE + timedelta(minutes=30),
            evidence_ids=(item.evidence_id,),
            falsifiers=("No commercial qualification occurs within three years.",),
        )
        with self.assertRaises(FutureEvidenceError):
            self.repository.add_causal_edge(edge)

    def test_available_edge_is_stored(self) -> None:
        item = evidence()
        self.repository.add_evidence(item)
        edge = CausalEdge(
            source_node="domestic_tool_availability",
            target_node="foreign_equipment_revenue",
            mechanism="Qualified domestic tools substitute for imported tools.",
            sign=-1,
            lag_min_days=180,
            lag_max_days=1095,
            prior_probability=0.25,
            posterior_probability=0.35,
            as_of=BASE + timedelta(minutes=30),
            evidence_ids=(item.evidence_id,),
            falsifiers=("No commercial qualification occurs within three years.",),
        )
        self.repository.add_causal_edge(edge)
        rows = self.repository.list_domain_payloads(
            "causal_edge", BASE + timedelta(hours=1)
        )
        self.assertEqual(rows[0]["edge_id"], edge.edge_id)

    def test_scenario_and_forecast_round_trip(self) -> None:
        item = evidence()
        self.repository.add_evidence(item)
        scenario_set = ScenarioSet(
            subject="NVDA China revenue",
            as_of=BASE + timedelta(minutes=10),
            scenarios=(
                Scenario("base", 0.6, ("Slow qualification",), -0.05),
                Scenario("downside", 0.3, ("Rapid qualification",), -0.2),
                Scenario("upside", 0.1, ("Policy easing",), 0.1),
            ),
            evidence_ids=(item.evidence_id,),
        )
        self.repository.add_scenario_set(scenario_set)
        forecast = Forecast(
            subject="NVDA",
            target_metric="China revenue opportunity",
            horizon_days=730,
            expected_change=-0.08,
            confidence=0.45,
            generated_at=BASE + timedelta(minutes=11),
            as_of=BASE + timedelta(minutes=10),
            evidence_ids=(item.evidence_id,),
            scenario_set_id=scenario_set.scenario_set_id,
        )
        self.repository.add_forecast(forecast)
        rows = self.repository.list_domain_payloads(
            "forecast", BASE + timedelta(hours=1)
        )
        self.assertEqual(rows[0]["forecast_id"], forecast.forecast_id)

    def test_forecast_requires_existing_scenario_set(self) -> None:
        item = evidence()
        self.repository.add_evidence(item)
        forecast = Forecast(
            subject="NVDA",
            target_metric="revenue",
            horizon_days=365,
            expected_change=0.0,
            confidence=0.3,
            generated_at=BASE + timedelta(minutes=10),
            as_of=BASE + timedelta(minutes=10),
            evidence_ids=(item.evidence_id,),
            scenario_set_id="missing",
        )
        with self.assertRaises(RepositoryError):
            self.repository.add_forecast(forecast)

    def test_repository_persists_across_reopen(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "research.sqlite"
            first = SQLiteRepository(path)
            item = evidence()
            first.add_evidence(item)
            first.close()

            second = SQLiteRepository(path)
            try:
                self.assertIsNotNone(second.get_evidence(item.evidence_id))
            finally:
                second.close()


if __name__ == "__main__":
    unittest.main()
