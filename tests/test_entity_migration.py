from __future__ import annotations

from contextlib import closing
from dataclasses import replace
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from causal_investment_engine import SQLiteResearchRepository
from causal_investment_engine.repository import ImmutableRecordConflict, migrations
from causal_investment_engine.repository.migrations import apply_migrations
from causal_investment_engine.repository.serialization import (
    canonical_record_json, encode_datetime, immutable_record_hash,
)
from factories import make_edge, make_event, make_forecast, make_scenarios, timestamp
from test_article_family_migration import relationship, seed_evidence
from test_claim_repository import CONTENT, make_claim
from test_entity_repository import make_entity, make_mention, seed_entity_claims
from test_ingestion_migration import insert_rows, schema_snapshot
from test_ingestion_service import make_envelope, make_source


def entity_row_values(record=None) -> dict[str, object]:
    record = record or make_entity()
    values = json.loads(canonical_record_json(record))
    values["aliases_json"] = json.dumps(values.pop("aliases"), ensure_ascii=False)
    values["evidence_ids_json"] = json.dumps(values.pop("evidence_ids"), ensure_ascii=False)
    return {**values, "record_hash": immutable_record_hash(record),
            "inserted_at": encode_datetime(timestamp(6))}


def mention_row_values(record=None) -> dict[str, object]:
    record = record or make_mention()
    values = json.loads(canonical_record_json(record))
    span = values.pop("span")
    values.update(evidence_id=span["evidence_id"], span_start=span["start"],
                  span_end=span["end"], quote=span["quote"])
    values["entity_version_ids_json"] = json.dumps(values.pop("entity_version_ids"), ensure_ascii=False)
    values["basis_evidence_ids_json"] = json.dumps(values.pop("basis_evidence_ids"), ensure_ascii=False)
    return {**values, "record_hash": immutable_record_hash(record),
            "inserted_at": encode_datetime(timestamp(6))}


class EntityMigrationTests(unittest.TestCase):
    def test_v5_upgrade_preserves_all_existing_schema_rows_hashes_and_ledger(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "version-five.sqlite3"
            with patch.object(migrations, "MIGRATIONS", migrations.MIGRATIONS[:5]):
                with SQLiteResearchRepository(database) as repo:
                    source = make_source()
                    repo.append_source_definition(source)
                    envelope = make_envelope(source)
                    repo.append_ingestion(envelope)
                    repo.append_ingestion(replace(envelope, evidence_id="alias"))
                    seed_entity_claims(repo)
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
                        for table, definition in before_schema.items() if definition[0] == "table"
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
                    self.assertEqual(current[:5] if table == "schema_migrations" else current,
                                     rows, table)
                self.assertEqual(repo.list_entities(), ())
                self.assertEqual(repo.list_claim_mentions(), ())
                self.assertFalse(repo.append_ingestion(envelope).inserted)
                self.assertFalse(repo.append_article_relationship(relationship()).inserted)
                self.assertFalse(repo.append_claim(make_claim()).inserted)
                self.assertEqual(repo.get_ingestion_envelope("alias"),
                                 replace(envelope, evidence_id="alias"))
                repo.append_entity_definition(make_entity())
                repo.append_claim_mention(make_mention())
                self.assertEqual(repo.get_entity_version("entity-v1"), make_entity())
                self.assertEqual(repo.get_claim_mention("mention-1"), make_mention())
                ledger = list(repo._connection.execute("SELECT * FROM schema_migrations"))
                apply_migrations(repo._connection)
                self.assertEqual(ledger, list(repo._connection.execute("SELECT * FROM schema_migrations")))

    def test_v6_failure_and_retry_preserve_ddl_ledger_and_caller_work(self) -> None:
        for nested in (False, True):
            with self.subTest(nested=nested), closing(sqlite3.connect(":memory:")) as connection:
                with patch.object(migrations, "MIGRATIONS", migrations.MIGRATIONS[:5]):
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
                apply_migrations(connection)
                self.assertIn("entity_definitions", schema_snapshot(connection))
                self.assertIn("claim_mentions", schema_snapshot(connection))
                self.assertEqual(connection.in_transaction, nested)
                if nested:
                    self.assertEqual(connection.execute("SELECT * FROM caller_records").fetchall(), [("pending",)])
                    connection.rollback()
                    self.assertEqual(schema_snapshot(connection), before)


class EntityMentionDatabaseGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = SQLiteResearchRepository()
        self.addCleanup(self.repo.close)
        seed_entity_claims(self.repo)
        self.connection = self.repo._connection

    def rows(self, table: str) -> list[tuple[object, ...]]:
        return [tuple(row) for row in self.connection.execute(f"SELECT * FROM {table} ORDER BY rowid")]

    def test_updates_deletes_and_replace_conflicts_are_blocked_without_recursive_triggers(self) -> None:
        self.connection.execute("PRAGMA recursive_triggers = OFF")
        entity = make_entity()
        entity_child = make_entity("entity-child", supersedes_entity_version_id=entity.entity_version_id)
        self.repo.append_entity_definition(entity)
        self.repo.append_entity_definition(entity_child)
        mention = make_mention()
        mention_child = make_mention("mention-child", information_cutoff=timestamp(2), generated_at=timestamp(2),
                                     available_to_model_at=timestamp(2), supersedes_mention_id=mention.mention_id)
        self.repo.append_claim_mentions((mention, mention_child))
        for table, row, changes in (
            ("entity_definitions", entity_row_values(entity), (
                {"canonical_name": "Changed"}, {"entity_version_id": "another-root"},
                {"entity_id": "another-identity"},
            )),
            ("entity_definitions", entity_row_values(entity_child), ({"entity_version_id": "fork"},)),
            ("claim_mentions", mention_row_values(mention), (
                {"method": "Changed"}, {"mention_id": "another-root"},
            )),
            ("claim_mentions", mention_row_values(mention_child), ({"mention_id": "fork"},)),
        ):
            before = self.rows(table)
            for query in (f"UPDATE {table} SET ontology_version = 'changed'", f"DELETE FROM {table}"):
                with self.subTest(query=query), self.assertRaises(sqlite3.IntegrityError):
                    self.connection.execute(query)
                self.assertEqual(self.rows(table), before)
            for change in changes:
                with self.subTest(table=table, change=change), self.assertRaises(sqlite3.IntegrityError):
                    insert_rows(self.connection, table, {**row, **change}, replace_existing=True)
                self.assertEqual(self.rows(table), before)

    def test_entity_parent_identity_type_and_times_are_guarded_with_deferred_foreign_keys(self) -> None:
        root = make_entity()
        self.repo.append_entity_definition(root)
        child = make_entity("child", observed_at=timestamp(2), available_to_model_at=timestamp(2),
                            supersedes_entity_version_id=root.entity_version_id)
        self.connection.execute("PRAGMA defer_foreign_keys = ON")
        before = self.rows("entity_definitions")
        for changes in (
            {"supersedes_entity_version_id": "missing"}, {"supersedes_entity_version_id": "child"},
            {"entity_id": "other"}, {"entity_type": "security"}, {"entity_type": "unknown"},
            {"observed_at": encode_datetime(timestamp(1, 12))},
            {"observed_at": encode_datetime(timestamp(1, 13)), "available_to_model_at": encode_datetime(timestamp(1, 13))},
            {"observed_at": encode_datetime(timestamp(3))},
            {"enabled": 2}, {"entity_version_id": ""},
        ):
            with self.subTest(changes=changes), self.assertRaises(sqlite3.IntegrityError):
                insert_rows(self.connection, "entity_definitions", {**entity_row_values(child), **changes})
            self.assertEqual(self.rows("entity_definitions"), before)

    def test_mention_claim_evidence_and_parent_references_cannot_be_deferred(self) -> None:
        self.repo.append_entity_definition(make_entity())
        root = make_mention()
        self.repo.append_claim_mention(root)
        self.repo.append_claim(make_claim("other-claim", claim_family_id="other"))
        child = make_mention("child", information_cutoff=timestamp(2), generated_at=timestamp(2),
                             available_to_model_at=timestamp(2), supersedes_mention_id=root.mention_id)
        self.connection.execute("PRAGMA defer_foreign_keys = ON")
        before = self.rows("claim_mentions")
        for changes in (
            {"claim_id": "missing"}, {"evidence_id": "missing"},
            {"supersedes_mention_id": "missing"}, {"supersedes_mention_id": "child"},
            {"claim_id": "other-claim"}, {"span_start": child.span.start + 1},
            {"span_end": child.span.end + 1}, {"quote": "output"},
        ):
            with self.subTest(changes=changes), self.assertRaises(sqlite3.IntegrityError):
                insert_rows(self.connection, "claim_mentions", {**mention_row_values(child), **changes})
            self.assertEqual(self.rows("claim_mentions"), before)

    def test_mention_scope_guard_compares_quote_bytes_after_nul(self) -> None:
        # SQL inserts do not validate spans; these intentionally synthetic rows
        # isolate the parent scope guard's handling of bytes after embedded NULs.
        root = mention_row_values()
        root["quote"] = "Prefix\x00 first"
        insert_rows(self.connection, "claim_mentions", root)
        child = {**root, "mention_id": "child", "supersedes_mention_id": "mention-1",
                 "information_cutoff": encode_datetime(timestamp(2)),
                 "generated_at": encode_datetime(timestamp(2)),
                 "available_to_model_at": encode_datetime(timestamp(2)),
                 "quote": "Prefix\x00 other"}
        with self.assertRaises(sqlite3.IntegrityError):
            insert_rows(self.connection, "claim_mentions", child)
        self.assertEqual(len(self.rows("claim_mentions")), 1)

    def test_mention_time_status_and_offset_guards(self) -> None:
        self.repo.append_entity_definition(make_entity())
        root = make_mention()
        self.repo.append_claim_mention(root)
        child = make_mention("child", information_cutoff=timestamp(2), generated_at=timestamp(2),
                             available_to_model_at=timestamp(2), supersedes_mention_id=root.mention_id)
        before = self.rows("claim_mentions")
        for changes in (
            {"information_cutoff": encode_datetime(timestamp(1, 17))},
            {"information_cutoff": encode_datetime(timestamp(3))},
            {"generated_at": encode_datetime(timestamp(3))},
            {"available_to_model_at": encode_datetime(timestamp(1))},
            {"status": "unknown"}, {"span_start": -1}, {"span_end": 0},
            {"span_start": 1.5}, {"span_end": "invalid"},
        ):
            with self.subTest(changes=changes), self.assertRaises(sqlite3.IntegrityError):
                insert_rows(self.connection, "claim_mentions", {**mention_row_values(child), **changes})
            self.assertEqual(self.rows("claim_mentions"), before)
        # Parent visibility is inclusive, independent of insertion wall-clock time.
        insert_rows(self.connection, "claim_mentions", {
            **mention_row_values(child), "information_cutoff": encode_datetime(root.available_to_model_at),
        })
        self.assertEqual(len(self.rows("claim_mentions")), 2)

    def test_root_mention_rejects_future_claim_and_evidence_without_parent(self) -> None:
        from factories import make_evidence

        self.repo.append_claim(make_claim("late-claim", claim_family_id="late",
                                          available_to_model_at=timestamp(3)))
        self.repo.append_evidence(make_evidence("late-evidence", family_id="late",
                                               available_at=timestamp(3)))
        for changes in ({"claim_id": "late-claim"}, {"evidence_id": "late-evidence"},
                        {"information_cutoff": encode_datetime(timestamp(1, 14))}):
            with self.subTest(changes=changes), self.assertRaises(sqlite3.IntegrityError):
                insert_rows(self.connection, "claim_mentions", {**mention_row_values(), **changes})
        self.assertEqual(self.rows("claim_mentions"), [])

    def test_multirow_conflict_rolls_back_valid_prefix_for_each_new_table(self) -> None:
        for table, first, second in (
            ("entity_definitions", entity_row_values(), entity_row_values(make_entity("other-root"))),
            ("claim_mentions", mention_row_values(), mention_row_values(make_mention("other-root"))),
        ):
            with self.subTest(table=table), self.assertRaises(sqlite3.IntegrityError):
                insert_rows(self.connection, table, first, second)
            self.assertEqual(self.rows(table), [])

    def test_entity_and_mention_reads_and_retries_verify_immutable_record_hashes(self) -> None:
        insert_rows(self.connection, "entity_definitions", {
            **entity_row_values(), "canonical_name": "Changed without a new hash",
        })
        insert_rows(self.connection, "claim_mentions", {
            **mention_row_values(), "method_version": "Changed without a new hash",
        })
        for operation in (
            lambda: self.repo.get_entity_version("entity-v1"),
            lambda: self.repo.get_entity("synthetic-output"),
            self.repo.list_entities, self.repo.list_entity_versions,
            lambda: self.repo.append_entity_definition(make_entity()),
            lambda: self.repo.get_claim_mention("mention-1"), self.repo.list_claim_mentions,
            lambda: self.repo.append_claim_mention(make_mention()),
        ):
            with self.subTest(operation=operation), self.assertRaises(ImmutableRecordConflict):
                operation()

    def test_reads_reject_invalid_json_array_shapes_or_candidate_counts(self) -> None:
        for index, changes in enumerate((
            {"aliases_json": "{}"}, {"evidence_ids_json": "[]"},
            {"evidence_ids_json": '[1]'}, {"aliases_json": "not json"},
        )):
            record = make_entity(f"bad-{index}", entity_id=f"bad-{index}")
            insert_rows(self.connection, "entity_definitions", {**entity_row_values(record), **changes})
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.repo.get_entity_version(record.entity_version_id)
        for index, changes in enumerate((
            {"entity_version_ids_json": "{}"}, {"entity_version_ids_json": "[]"},
            {"basis_evidence_ids_json": "[]"}, {"basis_evidence_ids_json": '[1]'},
        )):
            record = make_mention(f"bad-{index}")
            # Separate roots must have distinct scopes; raw rows intentionally
            # bypass Python citation validation to exercise reconstruction.
            insert_rows(self.connection, "claim_mentions", {
                **mention_row_values(record), "span_start": index,
                "span_end": index + len(record.span.quote), **changes,
            })
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.repo.get_claim_mention(record.mention_id)

    def test_entity_and_mention_boundaries_revalidate_forged_evidence_content_hashes(self) -> None:
        values = dict(self.connection.execute(
            "SELECT * FROM evidence_records WHERE evidence_id = 'evidence-1'"
        ).fetchone())
        values.update(evidence_id="forged", document_family_id="forged",
                      raw_content=CONTENT + " changed")
        insert_rows(self.connection, "evidence_records", values)
        with self.assertRaisesRegex(ValueError, "content_hash"):
            self.repo.append_entity_definition(make_entity(evidence_ids=("forged",)))
        self.repo.append_entity_definition(make_entity())
        with self.assertRaisesRegex(ValueError, "content_hash"):
            self.repo.append_claim_mention(make_mention(basis_evidence_ids=("forged",)))
        self.assertEqual(self.repo.list_claim_mentions(), ())


if __name__ == "__main__":
    unittest.main()
