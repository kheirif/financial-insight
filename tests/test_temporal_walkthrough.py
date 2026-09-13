"""Exercise the synthetic temporal replay and composed persistence boundaries."""

from dataclasses import replace
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from causal_investment_engine import (
    Horizon, LineageRelation, ReviewDecision, SQLiteResearchRepository,
)
from examples import temporal_graph_assembly as example


class TemporalWalkthroughTests(unittest.TestCase):
    def test_replay_preserves_reopened_inputs_horizon_and_unmet_gates(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "temporal.sqlite3"
            report = example.run_walkthrough(database)
            self.assertTrue(report["fixture_only"])
            self.assertEqual(report["horizon"], Horizon.FUNDAMENTAL_1Q_8Q.value)
            for name in ("strictly_lagged_cycle_allowed", "contemporaneous_cycle_rejected",
                         "financial_driver_reachable", "historical_review_pins_preserved"):
                self.assertTrue(report[name])
            self.assertIn("unestablished", report["causal_validity"])
            self.assertEqual(report["unmet_gates"], [
                "independent real-data labels", "causal identification", "forecast promotion",
            ])
            with SQLiteResearchRepository(database) as repo:
                assembly = repo.get_event_assembly(report["assembly_id"], as_of=example.at(11))
                graph = repo.get_temporal_graph_snapshot(report["snapshot_id"], as_of=example.at(20))
                self.assertIsNotNone(assembly)
                self.assertIsNotNone(graph)
                self.assertEqual(graph.assembly_id, assembly.assembly_id)
                self.assertEqual(graph.horizon, Horizon.FUNDAMENTAL_1Q_8Q)
                self.assertEqual(set(graph.edge_ids), {
                    "temporal-edge-out", "temporal-edge-feedback", "temporal-edge-financial",
                })
                self.assertEqual(graph.review_ids, ("temporal-edge-review",))
                self.assertEqual(repo.get_review(graph.review_ids[0]).decision, ReviewDecision.ACCEPT)
                self.assertEqual(repo.get_review("temporal-edge-review-rejected").decision,
                                 ReviewDecision.REJECT)
                self.assertEqual(repo.get_event(assembly.event_id).evidence_ids, assembly.evidence_ids)
                self.assertEqual(repo.list_event_assemblies(as_of=example.at(10)), ())
                self.assertEqual(repo.list_temporal_graph_snapshots(as_of=example.at(19)), ())
                self.assertEqual(repo.list_temporal_graph_snapshots(as_of=example.at(20)), (graph,))
                self.assertIsNone(repo.get_temporal_graph_snapshot("temporal-invalid-cycle"))

    def test_optimized_execution_performs_writes_and_keeps_checks_active(self):
        project = Path(__file__).resolve().parents[1]
        program = """
import json
import sys
from examples.temporal_graph_assembly import _check, run_walkthrough
report = run_walkthrough(sys.argv[1])
try:
    _check(False)
except AssertionError:
    report['optimized_checks_active'] = True
else:
    raise RuntimeError('optimized execution removed the replay checks')
print(json.dumps(report))
"""
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "optimized.sqlite3"
            result = subprocess.run(
                [sys.executable, "-O", "-c", program, str(database)],
                cwd=project, capture_output=True, text=True, check=True,
            )
            report = json.loads(result.stdout)
            self.assertTrue(report["optimized_checks_active"])
            self.assertTrue(report["historical_review_pins_preserved"])
            with SQLiteResearchRepository(database) as repo:
                self.assertEqual(len(repo.list_event_assemblies()), 1)
                self.assertEqual(len(repo.list_temporal_graph_snapshots()), 1)
                self.assertEqual(len(repo.list_causal_edges()), 4)
                graph = repo.get_temporal_graph_snapshot(report["snapshot_id"])
                self.assertEqual(graph.assembly_id, report["assembly_id"])
                self.assertIsNone(repo.get_temporal_graph_snapshot("temporal-invalid-cycle"))

    def test_leading_nul_identifiers_and_provenance_roundtrip_and_retry(self):
        provenance = {name: f"\x00{value}" for name, value in example.PROVENANCE.items()}
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "nul.sqlite3"
            with (patch.dict(example.PROVENANCE, provenance),
                  patch.object(example, "ONTOLOGY", provenance["ontology_version"]),
                  SQLiteResearchRepository(database) as repo):
                event, assembly = example.prepare_assembly(repo)
                assembly = replace(assembly, assembly_id="\x00assembly")
                self.assertTrue(repo.append_event_assembly(event, assembly).inserted)
                self.assertFalse(repo.append_event_assembly(event, assembly).inserted)
                graph = replace(example.prepare_graph(repo, assembly), snapshot_id="\x00graph")
                self.assertTrue(repo.append_temporal_graph_snapshot(graph).inserted)
                self.assertFalse(repo.append_temporal_graph_snapshot(graph).inserted)
            with SQLiteResearchRepository(database) as repo:
                restored_assembly = repo.get_event_assembly(assembly.assembly_id)
                restored_graph = repo.get_temporal_graph_snapshot(graph.snapshot_id)
                self.assertEqual(restored_assembly, assembly)
                self.assertEqual(restored_graph, graph)
                self.assertEqual(restored_graph.assembly_id, "\x00assembly")
                for name, value in provenance.items():
                    self.assertEqual(getattr(restored_assembly, name), value)
                    self.assertEqual(getattr(restored_graph, name), value)
                self.assertFalse(repo.append_event_assembly(event, assembly).inserted)
                self.assertFalse(repo.append_temporal_graph_snapshot(graph).inserted)

    def test_late_assembly_failure_rolls_back_event_and_children_with_transaction_ownership(self):
        for caller_owned in (False, True):
            with self.subTest(caller_owned=caller_owned), SQLiteResearchRepository(":memory:") as repo:
                event, assembly = example.prepare_assembly(repo)
                parent = replace(event, event_id="parent-event", available_to_model_at=example.at(8))
                repo.append_event(parent)
                event = replace(event, parent_event_id=parent.event_id, lineage_relation=LineageRelation.UPDATE)
                repo._connection.execute("""
                    CREATE TRIGGER synthetic_late_assembly_failure
                    BEFORE INSERT ON event_assemblies
                    WHEN EXISTS (SELECT 1 FROM events WHERE event_id = NEW.event_id)
                      AND EXISTS (SELECT 1 FROM event_evidence WHERE event_id = NEW.event_id)
                      AND EXISTS (SELECT 1 FROM event_lineage WHERE child_event_id = NEW.event_id)
                    BEGIN
                        SELECT RAISE(ABORT, 'synthetic late assembly failure');
                    END
                """)
                pending = replace(parent, event_id="caller-pending-event")
                if caller_owned:
                    repo._connection.execute("BEGIN")
                    repo.append_event(pending)
                with self.assertRaisesRegex(sqlite3.IntegrityError, "synthetic late assembly failure"):
                    repo.append_event_assembly(event, assembly)
                self.assertEqual(repo._connection.in_transaction, caller_owned)
                self.assertIsNone(repo.get_event(event.event_id))
                self.assertIsNone(repo.get_event_assembly(assembly.assembly_id))
                self.assertEqual(repo.get_event(parent.event_id), parent)
                for table, column in (("event_evidence", "event_id"),
                                      ("event_lineage", "child_event_id")):
                    count = repo._connection.execute(
                        f"SELECT count(*) FROM {table} WHERE {column} = ?", (event.event_id,)
                    ).fetchone()[0]
                    self.assertEqual(count, 0)
                if caller_owned:
                    self.assertEqual(repo.get_event(pending.event_id), pending)
                    repo._connection.rollback()
                    self.assertIsNone(repo.get_event(pending.event_id))
                    self.assertEqual(repo.get_event(parent.event_id), parent)
                repo._connection.execute("DROP TRIGGER synthetic_late_assembly_failure")
                self.assertTrue(repo.append_event_assembly(event, assembly).inserted)
                self.assertEqual(repo.get_event(event.event_id), event)

    def test_late_graph_insert_failure_preserves_caller_work_and_allows_retry(self):
        for caller_owned in (False, True):
            with self.subTest(caller_owned=caller_owned), SQLiteResearchRepository(":memory:") as repo:
                event, assembly = example.prepare_assembly(repo)
                repo.append_event_assembly(event, assembly)
                graph = example.prepare_graph(repo, assembly)
                repo._connection.execute("""
                    CREATE TRIGGER synthetic_late_graph_failure
                    BEFORE INSERT ON temporal_graph_snapshots
                    BEGIN
                        SELECT RAISE(ABORT, 'synthetic late graph failure');
                    END
                """)
                pending = replace(event, event_id="caller-pending-event")
                if caller_owned:
                    repo._connection.execute("BEGIN")
                    repo.append_event(pending)
                with self.assertRaisesRegex(sqlite3.IntegrityError, "synthetic late graph failure"):
                    repo.append_temporal_graph_snapshot(graph)
                self.assertEqual(repo._connection.in_transaction, caller_owned)
                self.assertIsNone(repo.get_temporal_graph_snapshot(graph.snapshot_id))
                self.assertEqual(repo.get_event_assembly(assembly.assembly_id), assembly)
                self.assertEqual(len(repo.list_causal_edges()), 3)
                if caller_owned:
                    self.assertEqual(repo.get_event(pending.event_id), pending)
                    repo._connection.rollback()
                    self.assertIsNone(repo.get_event(pending.event_id))
                    self.assertEqual(repo.get_event_assembly(assembly.assembly_id), assembly)
                repo._connection.execute("DROP TRIGGER synthetic_late_graph_failure")
                self.assertTrue(repo.append_temporal_graph_snapshot(graph).inserted)
                self.assertEqual(repo.get_temporal_graph_snapshot(graph.snapshot_id), graph)


if __name__ == "__main__":
    unittest.main()
