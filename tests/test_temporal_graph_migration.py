from __future__ import annotations

from contextlib import closing
from dataclasses import replace
from datetime import timedelta
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from causal_investment_engine import SQLiteResearchRepository
from causal_investment_engine.repository import migrations
from causal_investment_engine.repository.migrations import apply_migrations
from causal_investment_engine.repository.serialization import (
    canonical_record_json, encode_datetime, immutable_record_hash,
)
from examples.temporal_graph_assembly import prepare_assembly, prepare_graph
from factories import make_forecast, make_scenarios, timestamp
from test_article_family_migration import relationship, seed_evidence
from test_ingestion_migration import insert_rows, schema_snapshot
from test_ingestion_service import make_envelope, make_source
from test_review_repository import (
    make_review, make_run, make_run_claim, seed_extraction_evidence, seed_review_targets,
)


def snapshot_row_values(record) -> dict[str, object]:
    values = json.loads(canonical_record_json(record))
    values = {
        (f"{name}_json" if isinstance(value, list) else name):
        (json.dumps(value, ensure_ascii=False) if isinstance(value, list) else value)
        for name, value in values.items()
    }
    return {
        **values, "record_hash": immutable_record_hash(record),
        "inserted_at": encode_datetime(timestamp(6)),
    }


class TemporalGraphMigrationTests(unittest.TestCase):
    def test_v7_upgrade_preserves_existing_schema_rows_hashes_and_ledger(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "version-seven.sqlite3"
            with patch.object(migrations, "MIGRATIONS", migrations.MIGRATIONS[:7]):
                with SQLiteResearchRepository(database) as repo:
                    source = make_source()
                    repo.append_source_definition(source)
                    envelope = make_envelope(source)
                    repo.append_ingestion(envelope)
                    repo.append_ingestion(replace(envelope, evidence_id="alias"))
                    seed_review_targets(repo)
                    seed_extraction_evidence(repo)
                    repo.append_review(make_review())
                    repo.append_extraction_run(make_run(), (make_run_claim(),))
                    repo.append_scenario_set(make_scenarios())
                    repo.append_forecast(make_forecast())
                    seed_evidence(repo)
                    repo.append_article_relationship(relationship())
                    self.assertEqual(repo.schema_version, 7)
                    before_schema = schema_snapshot(repo._connection)
                    before_rows = {
                        table: [tuple(row) for row in repo._connection.execute(
                            f"SELECT * FROM {table} ORDER BY rowid"
                        )]
                        for table, definition in before_schema.items()
                        if definition[0] == "table"
                    }
            with SQLiteResearchRepository(database) as repo:
                self.assertEqual(repo.schema_version, repo.latest_supported_schema_version)
                after_schema = schema_snapshot(repo._connection)
                for name, definition in before_schema.items():
                    self.assertEqual(after_schema[name], definition, name)
                for table, rows in before_rows.items():
                    current = [tuple(row) for row in repo._connection.execute(
                        f"SELECT * FROM {table} ORDER BY rowid"
                    )]
                    self.assertEqual(
                        current[:7] if table == "schema_migrations" else current, rows, table,
                    )
                self.assertEqual(repo.list_event_assemblies(), ())
                self.assertEqual(repo.list_temporal_graph_snapshots(), ())
                self.assertFalse(repo.append_ingestion(envelope).inserted)
                self.assertFalse(repo.append_review(make_review()).inserted)
                self.assertFalse(repo.append_extraction_run(make_run(), (make_run_claim(),)).inserted)
                self.assertFalse(repo.append_forecast(make_forecast()).inserted)

                event, assembly = prepare_assembly(repo)
                repo.append_event_assembly(event, assembly)
                graph = prepare_graph(repo, assembly)
                repo.append_temporal_graph_snapshot(graph)
                self.assertEqual(repo.get_event_assembly(assembly.assembly_id), assembly)
                self.assertEqual(repo.get_temporal_graph_snapshot(graph.snapshot_id), graph)
                ledger = list(repo._connection.execute("SELECT * FROM schema_migrations"))
                apply_migrations(repo._connection)
                self.assertEqual(ledger, list(repo._connection.execute("SELECT * FROM schema_migrations")))

    def test_v8_failure_and_retry_preserve_ddl_ledger_and_caller_work(self) -> None:
        for nested in (False, True):
            with self.subTest(nested=nested), closing(sqlite3.connect(":memory:")) as connection:
                with patch.object(migrations, "MIGRATIONS", migrations.MIGRATIONS[:7]):
                    apply_migrations(connection)
                connection.execute("CREATE TABLE caller_records (value TEXT)")
                before = schema_snapshot(connection)
                ledger = connection.execute("SELECT * FROM schema_migrations").fetchall()
                if nested:
                    connection.execute("INSERT INTO caller_records VALUES ('pending')")

                def deny_ledger(action, table, column, database, trigger):
                    if action == sqlite3.SQLITE_INSERT and table == "schema_migrations":
                        return sqlite3.SQLITE_DENY
                    return sqlite3.SQLITE_OK

                connection.set_authorizer(deny_ledger)
                try:
                    with self.assertRaises(sqlite3.DatabaseError):
                        apply_migrations(connection)
                finally:
                    connection.set_authorizer(None)
                self.assertEqual(schema_snapshot(connection), before)
                self.assertEqual(connection.execute("SELECT * FROM schema_migrations").fetchall(), ledger)
                self.assertEqual(connection.in_transaction, nested)
                if nested:
                    self.assertEqual(connection.execute("SELECT * FROM caller_records").fetchall(), [("pending",)])
                apply_migrations(connection)
                self.assertIn("event_assemblies", schema_snapshot(connection))
                self.assertIn("temporal_graph_snapshots", schema_snapshot(connection))
                self.assertEqual(connection.in_transaction, nested)
                if nested:
                    self.assertEqual(connection.execute("SELECT * FROM caller_records").fetchall(), [("pending",)])
                    connection.rollback()
                    self.assertEqual(schema_snapshot(connection), before)
                    self.assertEqual(connection.execute("SELECT * FROM schema_migrations").fetchall(), ledger)


class TemporalGraphDatabaseGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = SQLiteResearchRepository()
        self.addCleanup(self.repo.close)
        self.connection = self.repo._connection
        self.event, self.assembly = prepare_assembly(self.repo)

    def rows(self, table: str) -> list[tuple[object, ...]]:
        return [tuple(row) for row in self.connection.execute(f"SELECT * FROM {table} ORDER BY rowid")]

    def test_update_delete_and_replace_cannot_mutate_analytical_snapshots(self) -> None:
        self.repo.append_event_assembly(self.event, self.assembly)
        graph = prepare_graph(self.repo, self.assembly)
        self.repo.append_temporal_graph_snapshot(graph)
        self.connection.execute("PRAGMA recursive_triggers = OFF")
        for table, record, collisions in (
            ("event_assemblies", self.assembly, (
                {"model_version": "changed"}, {"assembly_id": "new-assembly-same-event"},
            )),
            ("temporal_graph_snapshots", graph, ({"model_version": "changed"},)),
        ):
            before = self.rows(table)
            for query in (
                f"UPDATE {table} SET model_version = 'changed'", f"DELETE FROM {table}",
            ):
                with self.subTest(query=query), self.assertRaises(sqlite3.IntegrityError):
                    self.connection.execute(query)
                self.assertEqual(self.rows(table), before)
            for changes in collisions:
                with self.subTest(table=table, changes=changes), self.assertRaises(sqlite3.IntegrityError):
                    insert_rows(
                        self.connection, table, {**snapshot_row_values(record), **changes},
                        replace_existing=True,
                    )
                self.assertEqual(self.rows(table), before)

    def test_assembly_requires_existing_event_and_matching_availability_even_with_deferred_keys(self) -> None:
        self.repo.append_event(self.event)
        self.connection.execute("PRAGMA defer_foreign_keys = ON")
        for changes in (
            {"event_id": "missing-event"},
            {"available_to_model_at": encode_datetime(self.assembly.generated_at)},
            {"available_to_model_at": encode_datetime(self.assembly.available_to_model_at + timedelta(seconds=1))},
        ):
            with self.subTest(changes=changes), self.assertRaisesRegex(sqlite3.IntegrityError, "matching availability"):
                insert_rows(self.connection, "event_assemblies", {**snapshot_row_values(self.assembly), **changes})
        self.assertEqual(self.rows("event_assemblies"), [])
        insert_rows(self.connection, "event_assemblies", snapshot_row_values(self.assembly))
        self.assertEqual(self.repo.get_event_assembly(self.assembly.assembly_id), self.assembly)

    def test_graph_requires_model_visible_assembly_even_with_deferred_keys(self) -> None:
        self.repo.append_event_assembly(self.event, self.assembly)
        graph = prepare_graph(self.repo, self.assembly)
        self.connection.execute("PRAGMA defer_foreign_keys = ON")
        for changes in (
            {"assembly_id": "missing-assembly"},
            {"information_cutoff": encode_datetime(self.assembly.available_to_model_at - timedelta(microseconds=1))},
        ):
            with self.subTest(changes=changes), self.assertRaisesRegex(sqlite3.IntegrityError, "model-visible assembly"):
                insert_rows(self.connection, "temporal_graph_snapshots", {**snapshot_row_values(graph), **changes})
        self.assertEqual(self.rows("temporal_graph_snapshots"), [])
        insert_rows(self.connection, "temporal_graph_snapshots", snapshot_row_values(graph))
        self.assertEqual(self.repo.get_temporal_graph_snapshot(graph.snapshot_id), graph)

    def test_scalar_identifiers_provenance_horizon_and_chronology_are_guarded(self) -> None:
        self.repo.append_event(self.event)
        assembly_values = snapshot_row_values(self.assembly)
        for name in (
            "assembly_id", "method_version", "model_version", "prompt_version",
            "ontology_version", "data_snapshot_id",
        ):
            with self.subTest(table="event_assemblies", name=name), self.assertRaises(sqlite3.IntegrityError):
                insert_rows(self.connection, "event_assemblies", {**assembly_values, name: ""})
        for changes in (
            {"information_cutoff": encode_datetime(self.assembly.generated_at + timedelta(seconds=1))},
            {"generated_at": encode_datetime(self.assembly.available_to_model_at + timedelta(seconds=1))},
        ):
            with self.subTest(table="event_assemblies", changes=changes), self.assertRaises(sqlite3.IntegrityError):
                insert_rows(self.connection, "event_assemblies", {**assembly_values, **changes})
        self.assertEqual(self.rows("event_assemblies"), [])
        insert_rows(self.connection, "event_assemblies", assembly_values)
        self.connection.commit()
        graph = prepare_graph(self.repo, self.assembly)
        graph_values = snapshot_row_values(graph)
        changes_to_reject = [
            {name: ""} for name in (
                "snapshot_id", "method_version", "model_version", "prompt_version",
                "ontology_version", "data_snapshot_id",
            )
        ] + [
            {"horizon": "unknown"},
            {"information_cutoff": encode_datetime(graph.generated_at + timedelta(seconds=1))},
            {"generated_at": encode_datetime(graph.available_to_model_at + timedelta(seconds=1))},
            {"available_to_model_at": encode_datetime(graph.generated_at - timedelta(seconds=1))},
        ]
        for changes in changes_to_reject:
            with self.subTest(table="temporal_graph_snapshots", changes=changes), self.assertRaises(sqlite3.IntegrityError):
                insert_rows(self.connection, "temporal_graph_snapshots", {**graph_values, **changes})
        self.assertEqual(self.rows("temporal_graph_snapshots"), [])


if __name__ == "__main__":
    unittest.main()
