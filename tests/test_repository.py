from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from pathlib import Path
import sqlite3
import tempfile
import unittest

from causal_investment_engine.contracts import EvidenceStatus, LineageRelation
from causal_investment_engine.repository import (
    ImmutableRecordConflict,
    PointInTimeIntegrityError,
    SQLiteResearchRepository,
)

from factories import (
    make_edge,
    make_evidence,
    make_event,
    make_forecast,
    make_scenarios,
    timestamp,
)


class SQLiteRepositoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "research.sqlite3"
        self.repo = SQLiteResearchRepository(self.db_path)

    def tearDown(self) -> None:
        self.repo.close()
        self.temp_dir.cleanup()

    def test_migrations_are_current_and_idempotent(self) -> None:
        self.assertEqual(
            self.repo.schema_version, self.repo.latest_supported_schema_version
        )
        self.repo.close()
        self.repo = SQLiteResearchRepository(self.db_path)
        self.assertEqual(
            self.repo.schema_version, self.repo.latest_supported_schema_version
        )

    def test_point_in_time_query_excludes_later_evidence(self) -> None:
        early = make_evidence("evidence-early", available_at=timestamp(1))
        late = make_evidence("evidence-late", available_at=timestamp(3))
        self.repo.append_evidence(early)
        self.repo.append_evidence(late)

        visible = self.repo.list_evidence(as_of=timestamp(2))
        self.assertEqual([item.evidence_id for item in visible], ["evidence-early"])
        self.assertIsNone(self.repo.get_evidence("evidence-late", as_of=timestamp(2)))
        self.assertIsNotNone(
            self.repo.get_evidence("evidence-late", as_of=timestamp(3))
        )

    def test_correction_preserves_original_and_corrected_versions(self) -> None:
        original = make_evidence(
            "evidence-original", family_id="article-1", available_at=timestamp(1)
        )
        correction = make_evidence(
            "evidence-correction",
            family_id="article-1",
            content="corrected article content",
            available_at=timestamp(2),
            status=EvidenceStatus.CORROBORATED,
            parent_evidence_id=original.evidence_id,
            relation=LineageRelation.CORRECTION,
        )
        self.repo.append_evidence(original)
        self.repo.append_evidence(correction)

        versions = self.repo.list_evidence(document_family_id="article-1")
        self.assertEqual(
            [item.evidence_id for item in versions],
            ["evidence-original", "evidence-correction"],
        )
        self.assertEqual(versions[1].parent_evidence_id, original.evidence_id)
        self.assertEqual(versions[1].lineage_relation, LineageRelation.CORRECTION)
        self.assertEqual(versions[0].raw_content, original.raw_content)

    def test_denial_does_not_delete_reported_evidence(self) -> None:
        report = make_evidence(
            "evidence-report", family_id="claim-1", available_at=timestamp(1)
        )
        denial = make_evidence(
            "evidence-denial",
            family_id="claim-1",
            content="Company denies the reported roadmap.",
            available_at=timestamp(2),
            status=EvidenceStatus.DENIED,
            parent_evidence_id=report.evidence_id,
            relation=LineageRelation.DENIAL,
        )
        self.repo.append_evidence(report)
        self.repo.append_evidence(denial)

        versions = self.repo.list_evidence(document_family_id="claim-1")
        self.assertEqual(len(versions), 2)
        self.assertEqual(versions[0].evidence_status, EvidenceStatus.REPORTED)
        self.assertEqual(versions[1].evidence_status, EvidenceStatus.DENIED)

    def test_duplicate_content_is_canonicalized_deterministically(self) -> None:
        first = make_evidence(
            "evidence-a",
            family_id="article-1",
            content="identical content",
        )
        duplicate = replace(first, evidence_id="evidence-b")
        first_result = self.repo.append_evidence(first)
        duplicate_result = self.repo.append_evidence(duplicate)

        self.assertTrue(first_result.inserted)
        self.assertFalse(duplicate_result.inserted)
        self.assertEqual(duplicate_result.record_id, "evidence-a")
        self.assertEqual(duplicate_result.duplicate_of, "evidence-a")
        self.assertEqual(len(self.repo.list_evidence()), 1)

    def test_duplicate_content_with_conflicting_metadata_is_rejected(self) -> None:
        first = make_evidence(
            "evidence-a",
            family_id="article-1",
            content="identical content",
        )
        conflicting = replace(
            first,
            evidence_id="evidence-b",
            source_name="Different source",
        )
        self.repo.append_evidence(first)
        with self.assertRaises(ImmutableRecordConflict):
            self.repo.append_evidence(conflicting)

    def test_same_id_is_idempotent_but_changed_payload_conflicts(self) -> None:
        record = make_evidence("evidence-1")
        self.assertTrue(self.repo.append_evidence(record).inserted)
        self.assertFalse(self.repo.append_evidence(record).inserted)

        changed_content = "changed content"
        changed = replace(
            record,
            raw_content=changed_content,
            content_hash=record.sha256(changed_content),
        )
        with self.assertRaises(ImmutableRecordConflict):
            self.repo.append_evidence(changed)

    def test_database_triggers_reject_update_and_delete(self) -> None:
        record = make_evidence("evidence-1")
        self.repo.append_evidence(record)
        with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
            self.repo._connection.execute(  # noqa: SLF001 - verifies DB invariant
                "UPDATE evidence_records SET title = ? WHERE evidence_id = ?",
                ("mutated", record.evidence_id),
            )
        self.repo._connection.rollback()  # noqa: SLF001
        with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
            self.repo._connection.execute(  # noqa: SLF001 - verifies DB invariant
                "DELETE FROM evidence_records WHERE evidence_id = ?",
                (record.evidence_id,),
            )
        self.repo._connection.rollback()  # noqa: SLF001

    def test_event_cannot_reference_future_evidence(self) -> None:
        future_evidence = make_evidence(
            "evidence-future", available_at=timestamp(3)
        )
        self.repo.append_evidence(future_evidence)
        event = make_event(
            "event-1", (future_evidence.evidence_id,), available_at=timestamp(2)
        )
        with self.assertRaises(PointInTimeIntegrityError):
            self.repo.append_event(event)

    def test_event_lineage_preserves_report_denial_and_confirmation(self) -> None:
        report_evidence = make_evidence(
            "evidence-report", family_id="claim-1", available_at=timestamp(1)
        )
        denial_evidence = make_evidence(
            "evidence-denial",
            family_id="claim-1",
            content="The company denies the claim.",
            available_at=timestamp(2),
            status=EvidenceStatus.DENIED,
            parent_evidence_id=report_evidence.evidence_id,
            relation=LineageRelation.DENIAL,
        )
        confirmation_evidence = make_evidence(
            "evidence-confirmation",
            family_id="claim-1",
            content="A filing later confirms part of the claim.",
            available_at=timestamp(3),
            status=EvidenceStatus.CONFIRMED,
            parent_evidence_id=denial_evidence.evidence_id,
            relation=LineageRelation.CONFIRMATION,
        )
        for record in (report_evidence, denial_evidence, confirmation_evidence):
            self.repo.append_evidence(record)

        report = make_event(
            "event-report", (report_evidence.evidence_id,), available_at=timestamp(1, 13)
        )
        denial = make_event(
            "event-denial",
            (denial_evidence.evidence_id,),
            available_at=timestamp(2, 13),
            status=EvidenceStatus.DENIED,
            parent_event_id=report.event_id,
            relation=LineageRelation.DENIAL,
        )
        confirmation = make_event(
            "event-confirmation",
            (confirmation_evidence.evidence_id,),
            available_at=timestamp(3, 13),
            status=EvidenceStatus.CONFIRMED,
            parent_event_id=denial.event_id,
            relation=LineageRelation.CONFIRMATION,
        )
        for event in (report, denial, confirmation):
            self.repo.append_event(event)

        all_versions = self.repo.list_event_family(confirmation.event_id)
        self.assertEqual(
            [item.event_id for item in all_versions],
            ["event-report", "event-denial", "event-confirmation"],
        )
        visible_on_day_two = self.repo.list_event_family(
            report.event_id, as_of=timestamp(2, 23)
        )
        self.assertEqual(
            [item.event_id for item in visible_on_day_two],
            ["event-report", "event-denial"],
        )

    def test_causal_edge_cannot_use_future_evidence(self) -> None:
        early = make_evidence("evidence-early", available_at=timestamp(1))
        future = make_evidence("evidence-future", available_at=timestamp(3))
        self.repo.append_evidence(early)
        self.repo.append_evidence(future)
        event = make_event(
            "event-1", (early.evidence_id,), available_at=timestamp(1, 13)
        )
        self.repo.append_event(event)

        edge = make_edge(
            event_id=event.event_id,
            evidence_ids=(early.evidence_id, future.evidence_id),
            cutoff=timestamp(2),
        )
        with self.assertRaises(PointInTimeIntegrityError):
            self.repo.append_causal_edge(edge)

    def test_causal_edge_round_trip(self) -> None:
        evidence = make_evidence("evidence-1", available_at=timestamp(1))
        self.repo.append_evidence(evidence)
        event = make_event(
            "event-1", (evidence.evidence_id,), available_at=timestamp(1, 13)
        )
        self.repo.append_event(event)
        edge = make_edge(event_id=event.event_id, cutoff=timestamp(1, 13))
        self.repo.append_causal_edge(edge)
        self.assertEqual(self.repo.list_causal_edges(event_id=event.event_id), (edge,))

    def test_scenario_set_is_idempotent_but_cannot_be_rewritten(self) -> None:
        evidence = make_evidence("evidence-1", available_at=timestamp(1))
        self.repo.append_evidence(evidence)
        event = make_event(
            "event-1", (evidence.evidence_id,), available_at=timestamp(1, 13)
        )
        self.repo.append_event(event)
        scenarios = make_scenarios(
            event_id=event.event_id, cutoff=timestamp(1, 13)
        )
        self.assertTrue(
            all(result.inserted for result in self.repo.append_scenario_set(scenarios))
        )
        self.assertTrue(
            all(not result.inserted for result in self.repo.append_scenario_set(scenarios))
        )

        rewritten = list(scenarios)
        rewritten[0] = replace(rewritten[0], probability=0.5)
        rewritten[1] = replace(rewritten[1], probability=0.3)
        with self.assertRaises(ImmutableRecordConflict):
            self.repo.append_scenario_set(rewritten)

    def test_forecast_cannot_reference_scenario_with_later_cutoff(self) -> None:
        evidence = make_evidence("evidence-1", available_at=timestamp(1))
        self.repo.append_evidence(evidence)
        event = make_event(
            "event-1", (evidence.evidence_id,), available_at=timestamp(1, 13)
        )
        self.repo.append_event(event)
        later_cutoff = timestamp(2)
        scenarios = make_scenarios(event_id=event.event_id, cutoff=later_cutoff)
        self.repo.append_scenario_set(scenarios)

        forecast = make_forecast(
            event_id=event.event_id, cutoff=timestamp(1, 23)
        )
        forecast = replace(
            forecast,
            generated_at=scenarios[0].generated_at + timedelta(minutes=5),
        )
        with self.assertRaises(PointInTimeIntegrityError):
            self.repo.append_forecast(forecast)

    def test_scenario_and_forecast_round_trip(self) -> None:
        evidence = make_evidence("evidence-1", available_at=timestamp(1))
        self.repo.append_evidence(evidence)
        event = make_event(
            "event-1", (evidence.evidence_id,), available_at=timestamp(1, 13)
        )
        self.repo.append_event(event)
        scenarios = make_scenarios(
            event_id=event.event_id, cutoff=timestamp(1, 13)
        )
        results = self.repo.append_scenario_set(scenarios)
        self.assertTrue(all(item.inserted for item in results))
        self.assertEqual(
            self.repo.list_scenarios(scenario_set_id="scenario-set-1"), scenarios
        )

        forecast = make_forecast(
            event_id=event.event_id, cutoff=timestamp(1, 13)
        )
        self.repo.append_forecast(forecast)
        self.assertEqual(self.repo.list_forecasts(ticker="ASML"), (forecast,))

    def test_records_persist_across_repository_reopen(self) -> None:
        record = make_evidence("evidence-1")
        self.repo.append_evidence(record)
        self.repo.close()
        self.repo = SQLiteResearchRepository(self.db_path)
        self.assertEqual(self.repo.get_evidence(record.evidence_id), record)


if __name__ == "__main__":
    unittest.main()
