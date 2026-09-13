from __future__ import annotations

from dataclasses import replace
import sqlite3
import unittest

from causal_investment_engine.contracts import LineageRelation
from causal_investment_engine.repository import (
    ImmutableRecordConflict,
    SQLiteResearchRepository,
)

from factories import (
    make_edge,
    make_evidence,
    make_event,
    make_forecast,
    make_scenarios,
)


class AnalyticalTransactionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = SQLiteResearchRepository()
        self.connection = self.repo._connection
        self.evidence_ids = ("evidence-1", "evidence-2")
        for evidence_id in self.evidence_ids:
            self.repo.append_evidence(make_evidence(evidence_id))
        self.repo.append_event(make_event("event-1", self.evidence_ids))
        self.repo.append_scenario_set(make_scenarios())
        self.connection.execute("CREATE TABLE caller_markers(value TEXT NOT NULL)")
        self.event = make_event(
            "event-new", self.evidence_ids,
            parent_event_id="event-1", relation=LineageRelation.CONFIRMATION,
        )
        self.edge = make_edge(evidence_ids=self.evidence_ids)
        self.scenarios = tuple(
            replace(
                item, scenario_id=f"new-{item.scenario_id}",
                scenario_set_id="scenario-set-new",
            )
            for item in make_scenarios(evidence_ids=self.evidence_ids)
        )
        self.forecast = make_forecast(evidence_ids=self.evidence_ids)

    def tearDown(self) -> None:
        self.repo.close()

    def _operations(self):
        return (
            (
                "event", self.repo.append_event, self.event,
                replace(self.event, summary="Conflicting synthetic summary"),
            ),
            (
                "edge", self.repo.append_causal_edge, self.edge,
                replace(self.edge, mechanism="Conflicting synthetic mechanism"),
            ),
            (
                "scenario", self.repo.append_scenario_set, self.scenarios,
                (
                    replace(self.scenarios[0], assumptions=("Changed assumption",)),
                    *self.scenarios[1:],
                ),
            ),
            (
                "forecast", self.repo.append_forecast, self.forecast,
                replace(self.forecast, confidence=0.5),
            ),
        )

    def _audit_counts(self) -> dict[str, int]:
        tables = (
            "events", "event_evidence", "event_lineage",
            "causal_edges", "causal_edge_evidence", "scenarios",
            "scenario_evidence", "forecasts", "forecast_evidence",
            "forecast_monitoring_triggers",
        )
        return {
            table: self.connection.execute(
                f"SELECT COUNT(*) FROM {table}"
            ).fetchone()[0]
            for table in tables
        }

    def _marker_values(self) -> list[str]:
        return [
            row[0] for row in self.connection.execute("SELECT value FROM caller_markers")
        ]

    def _install_late_failure(self, kind: str) -> None:
        # Each failure happens after both the main row and dependent rows exist.
        # RAISE(FAIL) leaves those writes pending until the append rolls them back.
        table, condition = {
            "event": ("event_lineage", "NEW.child_event_id = 'event-new'"),
            "edge": ("causal_edge_evidence", "NEW.ordinal = 1"),
            "scenario": (
                "scenario_evidence", "NEW.scenario_id = 'new-scenario-downside'"
            ),
            "forecast": ("forecast_monitoring_triggers", "NEW.ordinal = 1"),
        }[kind]
        self.connection.execute(
            f"""
            CREATE TEMP TRIGGER synthetic_analytical_failure
            AFTER INSERT ON {table}
            WHEN {condition}
            BEGIN
                INSERT INTO caller_markers(value) VALUES ('trigger-write');
                SELECT RAISE(FAIL, 'synthetic late analytical failure');
            END
            """
        )

    def test_writer_lock_is_acquired_before_reading_persisted_references(self) -> None:
        for kind, append, record, _ in self._operations():
            with self.subTest(kind=kind):
                statements: list[str] = []
                self.connection.set_trace_callback(statements.append)
                try:
                    append(record)
                finally:
                    self.connection.set_trace_callback(None)
                self.assertEqual(statements[0].strip().upper(), "BEGIN IMMEDIATE")
                self.assertEqual(statements[-1].strip().upper(), "COMMIT")
                self.assertTrue(any(sql.lstrip().upper().startswith("SELECT")
                                    for sql in statements))

    def test_nested_success_retry_and_conflict_preserve_the_caller_transaction(self) -> None:
        baseline = self._audit_counts()
        for kind, append, record, changed in self._operations():
            with self.subTest(kind=kind):
                self.connection.execute("BEGIN")
                self.connection.execute(
                    "INSERT INTO caller_markers(value) VALUES ('caller-write')"
                )
                result = append(record)
                results = result if isinstance(result, tuple) else (result,)
                self.assertTrue(all(item.inserted for item in results))
                self.assertTrue(self.connection.in_transaction)
                retry = append(record)
                retries = retry if isinstance(retry, tuple) else (retry,)
                self.assertTrue(all(not item.inserted for item in retries))
                self.assertTrue(self.connection.in_transaction)
                after_success = self._audit_counts()
                with self.assertRaises(ImmutableRecordConflict):
                    append(changed)
                self.assertTrue(self.connection.in_transaction)
                self.assertEqual(self._audit_counts(), after_success)
                self.assertEqual(self._marker_values(), ["caller-write"])
                self.connection.rollback()
                self.assertEqual(self._audit_counts(), baseline)
                self.assertEqual(self._marker_values(), [])

    def test_late_failures_rollback_all_append_writes_and_allow_clean_retries(self) -> None:
        for kind, append, record, _ in self._operations():
            with self.subTest(kind=kind):
                baseline = self._audit_counts()
                self._install_late_failure(kind)
                with self.assertRaisesRegex(sqlite3.IntegrityError, "synthetic late"):
                    append(record)
                self.assertFalse(self.connection.in_transaction)
                self.assertEqual(self._audit_counts(), baseline)
                self.assertEqual(self._marker_values(), [])
                self.connection.execute("DROP TRIGGER synthetic_analytical_failure")
                result = append(record)
                results = result if isinstance(result, tuple) else (result,)
                self.assertTrue(all(item.inserted for item in results))

    def test_nested_late_failures_preserve_caller_writes_for_commit(self) -> None:
        baseline = self._audit_counts()
        for kind, append, record, _ in self._operations():
            with self.subTest(kind=kind):
                self._install_late_failure(kind)
                self.connection.execute("BEGIN")
                self.connection.execute(
                    "INSERT INTO caller_markers(value) VALUES (?)", (kind,)
                )
                before_markers = self._marker_values()
                with self.assertRaisesRegex(sqlite3.IntegrityError, "synthetic late"):
                    append(record)
                self.assertTrue(self.connection.in_transaction)
                self.assertEqual(self._audit_counts(), baseline)
                self.assertEqual(self._marker_values(), before_markers)
                self.connection.commit()
                self.assertEqual(self._marker_values(), before_markers)
                self.connection.execute("DROP TRIGGER synthetic_analytical_failure")

    def test_composed_analytical_pipeline_rolls_back_on_late_forecast_failure(self) -> None:
        baseline = self._audit_counts()
        edge = replace(self.edge, event_id=self.event.event_id)
        scenarios = tuple(
            replace(item, event_id=self.event.event_id) for item in self.scenarios
        )
        forecast = replace(
            self.forecast, event_id=self.event.event_id,
            scenario_id=scenarios[0].scenario_id,
        )
        self._install_late_failure("forecast")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "synthetic late"):
            with self.repo._write_transaction():
                self.repo.append_event(self.event)
                self.repo.append_causal_edge(edge)
                self.repo.append_scenario_set(scenarios)
                self.repo.append_forecast(forecast)
        self.assertFalse(self.connection.in_transaction)
        self.assertEqual(self._audit_counts(), baseline)
        self.assertEqual(self._marker_values(), [])


if __name__ == "__main__":
    unittest.main()
