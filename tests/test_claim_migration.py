from __future__ import annotations

from contextlib import closing
from dataclasses import replace
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from causal_investment_engine import LineageRelation, SQLiteResearchRepository
from causal_investment_engine.repository import ImmutableRecordConflict, migrations
from causal_investment_engine.repository.migrations import apply_migrations
from causal_investment_engine.repository.serialization import (
    canonical_record_json, encode_datetime, immutable_record_hash,
)
from factories import make_edge, make_event, make_forecast, make_scenarios, timestamp
from test_article_family_migration import relationship, seed_evidence
from test_claim_repository import make_claim, seed_claim_evidence
from test_ingestion_migration import insert_rows, schema_snapshot
from test_ingestion_service import make_envelope, make_source


def claim_row_values(record=None) -> dict[str, object]:
    record = record or make_claim()
    values = json.loads(canonical_record_json(record))
    spans = values.pop("spans")
    return {
        **values, "spans_json": json.dumps(spans, ensure_ascii=False),
        "record_hash": immutable_record_hash(record),
        "inserted_at": encode_datetime(timestamp(6)),
    }


class ClaimMigrationTests(unittest.TestCase):
    def test_v4_upgrade_preserves_existing_schema_audit_rows_hashes_and_ledger(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "version-four.sqlite3"
            with patch.object(migrations, "MIGRATIONS", migrations.MIGRATIONS[:4]):
                with SQLiteResearchRepository(database) as repo:
                    source = make_source()
                    repo.append_source_definition(source)
                    envelope = make_envelope(source)
                    repo.append_ingestion(envelope)
                    repo.append_ingestion(replace(envelope, evidence_id="alias"))
                    seed_claim_evidence(repo)
                    repo.append_event(make_event("event-1", ("evidence-1",)))
                    repo.append_causal_edge(make_edge())
                    repo.append_scenario_set(make_scenarios())
                    repo.append_forecast(make_forecast())
                    seed_evidence(repo)
                    repo.append_article_relationship(relationship())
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
                    self.assertEqual(current[:4] if table == "schema_migrations" else current,
                                     rows, table)
                self.assertEqual(repo.list_claims(), ())
                self.assertFalse(repo.append_ingestion(envelope).inserted)
                self.assertEqual(repo.get_ingestion_envelope("alias"),
                                 replace(envelope, evidence_id="alias"))
                self.assertFalse(repo.append_article_relationship(relationship()).inserted)
                repo.append_claim(make_claim())
                self.assertEqual(repo.get_claim("claim-1"), make_claim())
                ledger = list(repo._connection.execute("SELECT * FROM schema_migrations"))
                apply_migrations(repo._connection)
                self.assertEqual(ledger, list(repo._connection.execute(
                    "SELECT * FROM schema_migrations"
                )))

    def test_v5_failure_and_retry_roll_back_ddl_ledger_and_preserve_caller_work(self) -> None:
        for nested in (False, True):
            with self.subTest(nested=nested), closing(sqlite3.connect(":memory:")) as connection:
                with patch.object(migrations, "MIGRATIONS", migrations.MIGRATIONS[:4]):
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
                self.assertEqual(connection.execute(
                    "SELECT * FROM schema_migrations"
                ).fetchall(), ledger)
                self.assertEqual(connection.in_transaction, nested)
                apply_migrations(connection)
                self.assertIn("structured_claims", schema_snapshot(connection))
                self.assertEqual(connection.in_transaction, nested)
                if nested:
                    self.assertEqual(connection.execute(
                        "SELECT * FROM caller_records"
                    ).fetchall(), [("pending",)])
                    connection.rollback()
                    self.assertEqual(schema_snapshot(connection), before)


class ClaimDatabaseGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = SQLiteResearchRepository()
        self.addCleanup(self.repo.close)
        seed_claim_evidence(self.repo)
        self.connection = self.repo._connection

    def rows(self) -> list[tuple[object, ...]]:
        return [tuple(row) for row in self.connection.execute(
            "SELECT * FROM structured_claims ORDER BY rowid"
        )]

    def test_updates_deletes_and_replace_conflicts_are_blocked(self) -> None:
        self.connection.execute("PRAGMA recursive_triggers = OFF")
        self.repo.append_claim(make_claim())
        before = self.rows()
        for query in (
            "UPDATE structured_claims SET statement = 'changed'",
            "UPDATE structured_claims SET spans_json = '[]'",
            "DELETE FROM structured_claims",
        ):
            with self.subTest(query=query), self.assertRaises(sqlite3.IntegrityError):
                self.connection.execute(query)
            self.assertEqual(self.rows(), before)
        for changes in (
            {"statement": "changed"},
            {"claim_id": "new-root-with-same-family"},
            {"claim_family_id": "another-family"},
        ):
            with self.subTest(changes=changes), self.assertRaises(sqlite3.IntegrityError):
                insert_rows(self.connection, "structured_claims", {
                    **claim_row_values(), **changes,
                }, replace_existing=True)
            self.assertEqual(self.rows(), before)

    def test_parent_must_already_exist_in_same_family_despite_deferred_foreign_keys(self) -> None:
        self.repo.append_claim(make_claim())
        child = make_claim("child", parent_claim_id="claim-1",
                           lineage_relation=LineageRelation.UPDATE,
                           information_cutoff=timestamp(2), generated_at=timestamp(2),
                           available_to_model_at=timestamp(2))
        self.connection.execute("PRAGMA defer_foreign_keys = ON")
        before = self.rows()
        for changes in (
            {"parent_claim_id": "unknown"},
            {"parent_claim_id": "child"},
            {"claim_family_id": "other-family"},
            {"parent_claim_id": None},
            {"lineage_relation": None},
        ):
            with self.subTest(changes=changes), self.assertRaises(sqlite3.IntegrityError):
                insert_rows(self.connection, "structured_claims", {
                    **claim_row_values(child), **changes,
                })
            self.assertEqual(self.rows(), before)

    def test_parent_time_and_claim_chronology_guards(self) -> None:
        self.repo.append_claim(make_claim())
        child = make_claim("child", parent_claim_id="claim-1",
                           lineage_relation=LineageRelation.CORRECTION,
                           information_cutoff=timestamp(2), generated_at=timestamp(2),
                           available_to_model_at=timestamp(2))
        before = self.rows()
        for changes in (
            {"information_cutoff": encode_datetime(timestamp(1, 14))},
            {"information_cutoff": encode_datetime(timestamp(3))},
            {"generated_at": encode_datetime(timestamp(3))},
            {"available_to_model_at": encode_datetime(timestamp(1))},
        ):
            with self.subTest(changes=changes), self.assertRaises(sqlite3.IntegrityError):
                insert_rows(self.connection, "structured_claims", {
                    **claim_row_values(child), **changes,
                })
            self.assertEqual(self.rows(), before)
        insert_rows(self.connection, "structured_claims", {
            **claim_row_values(child),
            "information_cutoff": encode_datetime(timestamp(1, 15)),
        })
        self.assertEqual(len(self.rows()), 2)

    def test_status_relation_pairing_and_enum_guards(self) -> None:
        self.repo.append_claim(make_claim())
        child = make_claim("child", parent_claim_id="claim-1",
                           lineage_relation=LineageRelation.UPDATE,
                           information_cutoff=timestamp(2), generated_at=timestamp(2),
                           available_to_model_at=timestamp(2))
        before = self.rows()
        for changes in (
            {"status": "unknown"}, {"lineage_relation": "translation"},
            {"lineage_relation": "syndication"}, {"lineage_relation": "unknown"},
            {"status": "denied"}, {"lineage_relation": "denial"},
            {"lineage_relation": "confirmation"}, {"lineage_relation": "supersession"},
        ):
            with self.subTest(changes=changes), self.assertRaises(sqlite3.IntegrityError):
                insert_rows(self.connection, "structured_claims", {
                    **claim_row_values(child), **changes,
                })
            self.assertEqual(self.rows(), before)
        with self.assertRaises(sqlite3.IntegrityError):
            insert_rows(self.connection, "structured_claims", {
                **claim_row_values(make_claim("denied-root", claim_family_id="other")),
                "status": "denied",
            })

    def test_multirow_invalid_insert_rolls_back_valid_prefix(self) -> None:
        with self.assertRaises(sqlite3.IntegrityError):
            insert_rows(self.connection, "structured_claims", claim_row_values(), {
                **claim_row_values(make_claim("second-root")),
            })
        self.assertEqual(self.rows(), [])

    def test_read_and_retry_reject_a_payload_with_a_forged_record_hash(self) -> None:
        record = make_claim()
        insert_rows(self.connection, "structured_claims", {
            **claim_row_values(record), "statement": "Altered direct SQL statement",
        })
        for operation in (
            lambda: self.repo.get_claim(record.claim_id),
            self.repo.list_claims,
            lambda: self.repo.append_claim(record),
        ):
            with self.subTest(operation=operation), self.assertRaises(ImmutableRecordConflict):
                operation()

    def test_read_rejects_malformed_or_unrecognized_span_shapes(self) -> None:
        for index, spans_json in enumerate((
            "not json", "{}", "[]", '[{"evidence_id":"evidence-1"}]',
            '[{"evidence_id":"evidence-1","start":0,"end":1,"quote":"S","extra":1}]',
            '[{"evidence_id":"evidence-1","start":false,"end":1,"quote":"S"}]',
        )):
            record = make_claim(f"malformed-{index}", claim_family_id=f"malformed-{index}")
            insert_rows(self.connection, "structured_claims", {
                **claim_row_values(record), "spans_json": spans_json,
            })
            with self.subTest(spans=spans_json), self.assertRaises(ValueError):
                self.repo.get_claim(record.claim_id)


if __name__ == "__main__":
    unittest.main()
