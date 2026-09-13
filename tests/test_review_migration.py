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
from causal_investment_engine.repository import ImmutableRecordConflict, ReferentialIntegrityError, migrations
from causal_investment_engine.repository.migrations import apply_migrations
from causal_investment_engine.repository.serialization import (
    canonical_record_json, encode_datetime, immutable_record_hash,
)
from factories import make_forecast, make_scenarios, timestamp
from test_article_family_migration import relationship, seed_evidence
from test_ingestion_migration import insert_rows, schema_snapshot
from test_ingestion_service import make_envelope, make_source
from test_review_repository import (
    make_review, make_run, make_run_claim, seed_extraction_evidence, seed_review_targets,
)


def review_row_values(record=None) -> dict[str, object]:
    record = record or make_review()
    values = json.loads(canonical_record_json(record))
    values["evidence_ids_json"] = json.dumps(values.pop("evidence_ids"), ensure_ascii=False)
    values["basis_review_ids_json"] = json.dumps(values.pop("basis_review_ids"), ensure_ascii=False)
    return {**values, "record_hash": immutable_record_hash(record), "inserted_at": encode_datetime(timestamp(6))}


def run_row_values(record=None) -> dict[str, object]:
    record = record or make_run()
    values = json.loads(canonical_record_json(record))
    values["claim_ids_json"] = json.dumps(values.pop("claim_ids"), ensure_ascii=False)
    values["abstentions_json"] = json.dumps(values.pop("abstentions"), ensure_ascii=False)
    return {**values, "record_hash": immutable_record_hash(record), "inserted_at": encode_datetime(timestamp(6))}


class ReviewExtractionMigrationTests(unittest.TestCase):
    def test_v6_upgrade_preserves_existing_audit_schema_rows_hashes_and_ledger(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "version-six.sqlite3"
            with patch.object(migrations, "MIGRATIONS", migrations.MIGRATIONS[:6]):
                with SQLiteResearchRepository(database) as repo:
                    source = make_source()
                    repo.append_source_definition(source)
                    envelope = make_envelope(source)
                    repo.append_ingestion(envelope)
                    repo.append_ingestion(replace(envelope, evidence_id="alias"))
                    seed_review_targets(repo)
                    seed_extraction_evidence(repo)
                    repo.append_claim(make_run_claim())
                    repo.append_scenario_set(make_scenarios())
                    repo.append_forecast(make_forecast())
                    seed_evidence(repo)
                    repo.append_article_relationship(relationship())
                    before_schema = schema_snapshot(repo._connection)
                    before_rows = {
                        table: [tuple(row) for row in repo._connection.execute(f"SELECT * FROM {table} ORDER BY rowid")]
                        for table, definition in before_schema.items() if definition[0] == "table"
                    }
            with SQLiteResearchRepository(database) as repo:
                self.assertEqual(repo.schema_version, repo.latest_supported_schema_version)
                after_schema = schema_snapshot(repo._connection)
                for name, definition in before_schema.items():
                    self.assertEqual(after_schema[name], definition, name)
                for table, rows in before_rows.items():
                    current = [tuple(row) for row in repo._connection.execute(f"SELECT * FROM {table} ORDER BY rowid")]
                    self.assertEqual(current[:6] if table == "schema_migrations" else current, rows, table)
                self.assertEqual(repo.list_reviews(), ())
                self.assertEqual(repo.list_extraction_runs(), ())
                self.assertFalse(repo.append_ingestion(envelope).inserted)
                self.assertFalse(repo.append_article_relationship(relationship()).inserted)
                self.assertFalse(repo.append_claim(make_run_claim()).inserted)
                repo.append_review(make_review())
                repo.append_extraction_run(make_run(), (make_run_claim(),))
                self.assertEqual(repo.get_review("review-1"), make_review())
                self.assertEqual(repo.get_extraction_run("run-1"), make_run())
                ledger = list(repo._connection.execute("SELECT * FROM schema_migrations"))
                apply_migrations(repo._connection)
                self.assertEqual(ledger, list(repo._connection.execute("SELECT * FROM schema_migrations")))

    def test_v7_failure_and_retry_preserve_ddl_ledger_and_caller_work(self) -> None:
        for nested in (False, True):
            with self.subTest(nested=nested), closing(sqlite3.connect(":memory:")) as connection:
                with patch.object(migrations, "MIGRATIONS", migrations.MIGRATIONS[:6]):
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
                self.assertIn("research_reviews", schema_snapshot(connection))
                self.assertIn("extraction_runs", schema_snapshot(connection))
                self.assertEqual(connection.in_transaction, nested)
                if nested:
                    self.assertEqual(connection.execute("SELECT * FROM caller_records").fetchall(), [("pending",)])
                    connection.rollback()
                    self.assertEqual(schema_snapshot(connection), before)


class ReviewExtractionDatabaseGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = SQLiteResearchRepository()
        self.addCleanup(self.repo.close)
        seed_review_targets(self.repo)
        seed_extraction_evidence(self.repo)
        self.connection = self.repo._connection

    def rows(self, table: str) -> list[tuple[object, ...]]:
        return [tuple(row) for row in self.connection.execute(f"SELECT * FROM {table} ORDER BY rowid")]

    def test_updates_deletes_and_replace_collisions_are_guarded(self) -> None:
        self.connection.execute("PRAGMA recursive_triggers = OFF")
        root = make_review()
        child = replace(root, review_id="child", information_cutoff=timestamp(2), generated_at=timestamp(2),
                        available_to_model_at=timestamp(2), supersedes_review_id=root.review_id)
        self.repo.append_reviews((root, child))
        self.repo.append_extraction_run(make_run(), (make_run_claim(),))
        for table, row, collisions in (
            ("research_reviews", review_row_values(root), ({"rationale": "Changed"}, {"review_id": "new-root"})),
            ("research_reviews", review_row_values(child), ({"review_id": "fork"},)),
            ("extraction_runs", run_row_values(), ({"extractor_version": "Changed"},)),
        ):
            before = self.rows(table)
            for query in (f"UPDATE {table} SET ontology_version = 'changed'", f"DELETE FROM {table}"):
                with self.subTest(query=query), self.assertRaises(sqlite3.IntegrityError):
                    self.connection.execute(query)
                self.assertEqual(self.rows(table), before)
            for changes in collisions:
                with self.subTest(table=table, changes=changes), self.assertRaises(sqlite3.IntegrityError):
                    insert_rows(self.connection, table, {**row, **changes}, replace_existing=True)
                self.assertEqual(self.rows(table), before)

    def test_polymorphic_review_targets_must_exist_and_be_visible(self) -> None:
        for target_type, target_id, too_early in (
            ("claim", "claim-1", timestamp(1, 14)),
            ("mention", "mention-1", timestamp(1, 17)),
            ("causal_edge", "edge-1", timestamp(1, 13)),
        ):
            for changes in ({"target_id": "missing"},
                            {"information_cutoff": encode_datetime(too_early)}):
                with self.subTest(target=target_type, changes=changes), self.assertRaises(sqlite3.IntegrityError):
                    insert_rows(self.connection, "research_reviews", {
                        **review_row_values(), "target_type": target_type, "target_id": target_id, **changes,
                    })
        self.assertEqual(self.rows("research_reviews"), [])

    def test_review_parent_scope_and_time_cannot_be_bypassed_by_deferred_foreign_keys(self) -> None:
        self.repo.append_review(make_review())
        self.connection.execute("PRAGMA defer_foreign_keys = ON")
        child = make_review("child", supersedes_review_id="review-1", information_cutoff=timestamp(2),
                             generated_at=timestamp(2), available_to_model_at=timestamp(2))
        before = self.rows("research_reviews")
        for changes in ({"supersedes_review_id": "missing"}, {"supersedes_review_id": "child"},
                        {"reviewer_id": "other"}, {"role": "adjudication"},
                        {"target_type": "mention", "target_id": "mention-1"},
                        {"information_cutoff": encode_datetime(timestamp(1, 21))}):
            with self.subTest(changes=changes), self.assertRaises(sqlite3.IntegrityError):
                insert_rows(self.connection, "research_reviews", {**review_row_values(child), **changes})
            self.assertEqual(self.rows("research_reviews"), before)

    def test_review_scalar_enums_identifiers_and_chronology_are_guarded(self) -> None:
        for changes in ({"target_type": "unknown"}, {"decision": "unknown"}, {"role": "unknown"},
                        {"review_id": ""}, {"reviewer_id": ""}, {"rationale": ""},
                        {"information_cutoff": encode_datetime(timestamp(3))},
                        {"generated_at": encode_datetime(timestamp(3))},
                        {"available_to_model_at": encode_datetime(timestamp(1))}):
            with self.subTest(changes=changes), self.assertRaises(sqlite3.IntegrityError):
                insert_rows(self.connection, "research_reviews", {**review_row_values(), **changes})
        self.assertEqual(self.rows("research_reviews"), [])

    def test_extraction_evidence_hash_and_time_guards_cannot_be_deferred(self) -> None:
        self.connection.execute("PRAGMA defer_foreign_keys = ON")
        for changes in ({"evidence_id": "missing"}, {"rules_evidence_id": "missing"},
                        {"rules_content_hash": "0" * 64}, {"rules_content_hash": "bad"},
                        {"information_cutoff": encode_datetime(timestamp(1, 11))},
                        {"generated_at": encode_datetime(timestamp(1, 12))},
                        {"available_to_model_at": encode_datetime(timestamp(1, 13))}):
            with self.subTest(changes=changes), self.assertRaises(sqlite3.IntegrityError):
                insert_rows(self.connection, "extraction_runs", {**run_row_values(), **changes})
        self.assertEqual(self.rows("extraction_runs"), [])

    def test_multirow_conflicts_roll_back_valid_prefix_for_new_tables(self) -> None:
        for table, first, second in (
            ("research_reviews", review_row_values(), review_row_values(make_review("same-scope"))),
            ("extraction_runs", run_row_values(), {**run_row_values(), "extractor_version": "other"}),
        ):
            with self.subTest(table=table), self.assertRaises(sqlite3.IntegrityError):
                insert_rows(self.connection, table, first, second)
            self.assertEqual(self.rows(table), [])

    def test_review_and_run_reads_and_retries_verify_stored_hashes(self) -> None:
        insert_rows(self.connection, "research_reviews", {**review_row_values(), "rationale": "Changed"})
        insert_rows(self.connection, "extraction_runs", {**run_row_values(), "extractor_version": "Changed"})
        for operation in (
            lambda: self.repo.get_review("review-1"), self.repo.list_reviews,
            lambda: self.repo.append_review(make_review()),
            lambda: self.repo.get_extraction_run("run-1"), self.repo.list_extraction_runs,
            lambda: self.repo.append_extraction_run(make_run(), (make_run_claim(),)),
        ):
            with self.subTest(operation=operation), self.assertRaises(ImmutableRecordConflict):
                operation()

    def test_reads_reject_malformed_review_arrays_and_run_nested_payloads(self) -> None:
        for index, changes in enumerate(({"evidence_ids_json": "[]"}, {"basis_review_ids_json": "{}"},
                                         {"evidence_ids_json": '[1]'}, {"basis_review_ids_json": '["unexpected"]'})):
            record = make_review(f"bad-{index}", reviewer_id=f"reviewer-{index}")
            insert_rows(self.connection, "research_reviews", {**review_row_values(record), **changes})
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.repo.get_review(record.review_id)
        for index, changes in enumerate((
            {"claim_ids_json": "{}"}, {"claim_ids_json": "[]"}, {"abstentions_json": "{}"},
            {"abstentions_json": '[{"reason":"missing span"}]'},
            {"abstentions_json": '[{"span":{"evidence_id":"evidence-1","start":0,"end":1,"quote":"S","extra":1},"reason":"x"}]'},
        )):
            record = make_run(f"bad-{index}")
            insert_rows(self.connection, "extraction_runs", {**run_row_values(record), **changes})
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.repo.get_extraction_run(record.run_id)

    def test_retry_rejects_direct_sql_run_with_missing_claim_instead_of_repairing_history(self) -> None:
        insert_rows(self.connection, "extraction_runs", run_row_values())
        with self.assertRaises(ReferentialIntegrityError):
            self.repo.append_extraction_run(make_run(), (make_run_claim(),))
        self.assertIsNone(self.repo.get_claim("extracted-1"))

    def test_review_and_extraction_boundaries_revalidate_forged_evidence_content(self) -> None:
        values = dict(self.connection.execute("SELECT * FROM evidence_records WHERE evidence_id = 'rules-1'").fetchone())
        values.update(evidence_id="forged", document_family_id="forged", raw_content="Different content with old hash")
        insert_rows(self.connection, "evidence_records", values)
        with self.assertRaisesRegex(ValueError, "content_hash"):
            self.repo.append_review(make_review(evidence_ids=("forged",)))
        with self.assertRaisesRegex(ValueError, "content_hash"):
            self.repo.append_extraction_run(make_run(rules_evidence_id="forged"), (make_run_claim(),))
        self.assertEqual(self.repo.list_reviews(), ())
        self.assertEqual(self.repo.list_extraction_runs(), ())
        self.assertIsNone(self.repo.get_claim("extracted-1"))


if __name__ == "__main__":
    unittest.main()
