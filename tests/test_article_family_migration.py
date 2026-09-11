from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
import json
from pathlib import Path
import sqlite3
import tempfile
from threading import Barrier
import unittest
from unittest.mock import patch

from causal_investment_engine import (
    ArticleRelationship, ArticleRelationshipRetraction, ArticleRelationType,
    SQLiteResearchRepository,
)
from causal_investment_engine.repository import ImmutableRecordConflict, migrations
from causal_investment_engine.repository.migrations import apply_migrations
from causal_investment_engine.repository.serialization import (
    canonical_record_json, encode_datetime, immutable_record_hash,
)
from factories import (
    make_edge, make_evidence, make_event, make_forecast, make_scenarios, timestamp,
)
from test_ingestion_migration import insert_rows, schema_snapshot
from test_ingestion_service import make_envelope, make_source


def relationship() -> ArticleRelationship:
    return ArticleRelationship(
        relationship_id="copy-a-b", evidence_id="a", related_evidence_id="b",
        relation_type=ArticleRelationType.EXACT_COPY,
        observed_at=timestamp(2), available_to_model_at=timestamp(3),
        method="synthetic-review", method_version="1",
    )


def retraction() -> ArticleRelationshipRetraction:
    return ArticleRelationshipRetraction(
        retraction_id="retract-a-b", relationship_id="copy-a-b",
        observed_at=timestamp(4), available_to_model_at=timestamp(5),
        reason="Synthetic review withdraws this grouping",
        method="synthetic-review", method_version="1", basis_evidence_id="basis",
    )


def row_values(record: object) -> dict[str, object]:
    return {
        **json.loads(canonical_record_json(record)),
        "record_hash": immutable_record_hash(record),
        "inserted_at": encode_datetime(timestamp(6)),
    }


def seed_evidence(repo: SQLiteResearchRepository) -> None:
    for identifier, content, day in (
        ("a", "Synthetic copy\x00 tail", 1),
        ("b", "Synthetic copy\x00 tail", 1),
        ("c", "Synthetic different content", 1),
        ("basis", "Synthetic declaration", 1),
        ("future", "Synthetic late declaration", 5),
    ):
        repo.append_evidence(make_evidence(
            identifier, family_id=f"family-{identifier}", content=content,
            available_at=timestamp(day),
        ))


class ArticleFamilyMigrationTests(unittest.TestCase):
    def test_v3_upgrade_preserves_all_existing_audit_rows_hashes_and_schema(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "version-three.sqlite3"
            with patch.object(migrations, "MIGRATIONS", migrations.MIGRATIONS[:3]):
                with SQLiteResearchRepository(database) as repo:
                    source = make_source()
                    repo.append_source_definition(source)
                    envelope = make_envelope(source)
                    repo.append_ingestion(envelope)
                    repo.append_ingestion(replace(envelope, evidence_id="alias"))
                    repo.append_evidence(make_evidence("evidence-1"))
                    repo.append_event(make_event("event-1", ("evidence-1",)))
                    repo.append_causal_edge(make_edge())
                    repo.append_scenario_set(make_scenarios())
                    repo.append_forecast(make_forecast())
                    original_schema = schema_snapshot(repo._connection)
                    original_rows = {
                        name: [tuple(row) for row in repo._connection.execute(
                            f"SELECT * FROM {name} ORDER BY rowid"
                        )]
                        for name, row in original_schema.items() if row[0] == "table"
                    }
            with SQLiteResearchRepository(database) as repo:
                self.assertEqual(repo.schema_version, repo.latest_supported_schema_version)
                new_schema = schema_snapshot(repo._connection)
                for name, definition in original_schema.items():
                    self.assertEqual(new_schema[name], definition)
                for table, rows in original_rows.items():
                    current = [tuple(row) for row in repo._connection.execute(
                        f"SELECT * FROM {table} ORDER BY rowid"
                    )]
                    if table == "schema_migrations":
                        self.assertEqual(current[:3], rows)
                    else:
                        self.assertEqual(current, rows, table)
                self.assertEqual(repo.list_article_relationships(), ())
                self.assertEqual(repo.list_article_relationship_retractions(), ())
                self.assertEqual(repo.get_ingestion_envelope("alias"),
                                 replace(envelope, evidence_id="alias"))
                self.assertFalse(repo.append_ingestion(envelope).inserted)
                ledger = list(repo._connection.execute("SELECT * FROM schema_migrations"))
                apply_migrations(repo._connection)
                self.assertEqual(ledger, list(repo._connection.execute(
                    "SELECT * FROM schema_migrations"
                )))

    def test_v4_failure_and_retry_preserve_schema_ledger_and_caller_work(self) -> None:
        for nested in (False, True):
            with self.subTest(nested=nested), closing(sqlite3.connect(":memory:")) as connection:
                with patch.object(migrations, "MIGRATIONS", migrations.MIGRATIONS[:3]):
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
                self.assertIn("article_relationships", schema_snapshot(connection))
                self.assertEqual(connection.in_transaction, nested)
                if nested:
                    self.assertEqual(connection.execute(
                        "SELECT * FROM caller_records"
                    ).fetchall(), [("pending",)])
                    connection.rollback()
                    self.assertEqual(schema_snapshot(connection), before)


class ArticleFamilyDatabaseGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = SQLiteResearchRepository()
        self.addCleanup(self.repo.close)
        self.connection = self.repo._connection
        seed_evidence(self.repo)

    def rows(self, table: str) -> list[tuple[object, ...]]:
        return [tuple(row) for row in self.connection.execute(
            f"SELECT * FROM {table} ORDER BY rowid"
        )]

    def test_updates_deletes_and_all_replace_collisions_are_blocked(self) -> None:
        self.connection.execute("PRAGMA recursive_triggers = OFF")
        self.repo.append_article_relationship(relationship())
        self.repo.append_article_relationship_retraction(retraction())
        for table, record in (
            ("article_relationships", relationship()),
            ("article_relationship_retractions", retraction()),
        ):
            original = self.rows(table)
            for query in (f"UPDATE {table} SET method = 'changed'", f"DELETE FROM {table}"):
                with self.subTest(query=query), self.assertRaises(sqlite3.IntegrityError):
                    self.connection.execute(query)
                self.assertEqual(self.rows(table), original)
            with self.assertRaises(sqlite3.IntegrityError):
                insert_rows(self.connection, table, {
                    **row_values(record), "method": "changed",
                }, replace_existing=True)
            self.assertEqual(self.rows(table), original)
        with self.assertRaises(sqlite3.IntegrityError):
            insert_rows(self.connection, "article_relationship_retractions", {
                **row_values(retraction()), "retraction_id": "other-id",
            }, replace_existing=True)
        self.assertEqual(len(self.rows("article_relationship_retractions")), 1)

    def test_link_references_and_time_guards_cannot_be_deferred(self) -> None:
        self.connection.execute("PRAGMA defer_foreign_keys = ON")
        for changes in (
            {"evidence_id": "absent"}, {"related_evidence_id": "missing"},
            {"basis_evidence_id": "missing"}, {"basis_evidence_id": "future"},
            {"related_evidence_id": "future", "relation_type": "declared_syndication",
             "basis_evidence_id": "basis"},
            {"observed_at": encode_datetime(timestamp(1, 11))},
            {"available_to_model_at": encode_datetime(timestamp(1))},
            {"relation_type": "declared_syndication"},
            {"relation_type": "unknown"}, {"evidence_id": "b"},
            {"evidence_id": "b", "related_evidence_id": "a"},
        ):
            with self.subTest(changes=changes), self.assertRaises(sqlite3.IntegrityError):
                insert_rows(self.connection, "article_relationships", {
                    **row_values(relationship()), **changes,
                })
            self.assertEqual(self.rows("article_relationships"), [])

    def test_exact_copy_guard_compares_raw_bytes_even_if_hash_was_forged(self) -> None:
        candidate = dict(self.connection.execute(
            "SELECT * FROM evidence_records WHERE evidence_id = 'b'"
        ).fetchone())
        # Same digest but different text after a NUL: no prefix or hash-only match.
        candidate.update(evidence_id="forged", document_family_id="forged-family",
                         raw_content="Synthetic copy\x00 changed")
        insert_rows(self.connection, "evidence_records", candidate)
        with self.assertRaisesRegex(sqlite3.IntegrityError, "identical content"):
            insert_rows(self.connection, "article_relationships", {
                **row_values(relationship()), "related_evidence_id": "forged",
            })
        with self.assertRaises(ValueError):
            self.repo.append_article_relationship(replace(
                relationship(), related_evidence_id="forged"
            ))
        self.assertEqual(self.rows("article_relationships"), [])

    def test_retraction_requires_visible_existing_parent_and_basis(self) -> None:
        self.repo.append_article_relationship(relationship())
        self.connection.execute("PRAGMA defer_foreign_keys = ON")
        for changes in (
            {"relationship_id": "missing"}, {"basis_evidence_id": "missing"},
            {"basis_evidence_id": "future"}, {"basis_evidence_id": None},
            {"observed_at": encode_datetime(timestamp(2))},
            {"available_to_model_at": encode_datetime(timestamp(3))},
        ):
            with self.subTest(changes=changes), self.assertRaises(sqlite3.IntegrityError):
                insert_rows(self.connection, "article_relationship_retractions", {
                    **row_values(retraction()), **changes,
                })
            self.assertEqual(self.rows("article_relationship_retractions"), [])

    def test_multirow_invalid_relationship_rolls_back_valid_prefix(self) -> None:
        with self.assertRaises(sqlite3.IntegrityError):
            insert_rows(self.connection, "article_relationships",
                        row_values(relationship()), {
                            **row_values(relationship()), "relationship_id": "bad",
                            "related_evidence_id": "c",
                        })
        self.assertEqual(self.rows("article_relationships"), [])


class ArticleFamilyConcurrencyTests(unittest.TestCase):
    def test_concurrent_retries_and_competing_retractions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "concurrent.sqlite3"
            with SQLiteResearchRepository(database) as repo:
                seed_evidence(repo)
            barrier = Barrier(2)

            def append_link(_):
                with SQLiteResearchRepository(database) as repo:
                    barrier.wait(timeout=10)
                    return repo.append_article_relationship(relationship()).inserted

            with ThreadPoolExecutor(max_workers=2) as executor:
                self.assertEqual(sorted(executor.map(append_link, range(2))), [False, True])

            def append_retraction(index):
                with SQLiteResearchRepository(database) as repo:
                    barrier.wait(timeout=10)
                    try:
                        return repo.append_article_relationship_retraction(replace(
                            retraction(), retraction_id=f"retraction-{index}"
                        )).inserted
                    except ImmutableRecordConflict:
                        return False

            with ThreadPoolExecutor(max_workers=2) as executor:
                self.assertEqual(sorted(executor.map(append_retraction, range(2))),
                                 [False, True])
            with SQLiteResearchRepository(database) as repo:
                self.assertEqual(len(repo.list_article_relationships()), 1)
                self.assertEqual(len(repo.list_article_relationship_retractions()), 1)


if __name__ == "__main__":
    unittest.main()
