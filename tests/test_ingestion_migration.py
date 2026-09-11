from __future__ import annotations

from contextlib import closing
from dataclasses import replace
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from causal_investment_engine import (
    LicenseClass,
    LineageRelation,
    SourceDefinition,
    SourceTier,
    SourceType,
    SourceUse,
)
from causal_investment_engine.repository import SQLiteResearchRepository, migrations
from causal_investment_engine.repository.migrations import apply_migrations

from factories import (
    append_legacy_evidence,
    make_edge,
    make_evidence,
    make_event,
    make_forecast,
    make_scenarios,
    timestamp,
)


def make_source(source_id: str = "synthetic-source") -> SourceDefinition:
    return SourceDefinition(
        source_id=source_id,
        source_version_id=f"{source_id}-v1",
        source_name="Example News",
        source_tier=SourceTier.HIGH_TRUST_NEWS,
        source_type=SourceType.NEWS_PROVIDER,
        is_primary=False,
        license_class=LicenseClass.SYNTHETIC,
        allowed_uses=(SourceUse.RAW_STORAGE, SourceUse.INTERNAL_RESEARCH),
        license_reference="synthetic-test-license",
        redistribution_constraints="Synthetic fixtures only",
        cadence="event_driven",
        active_from=timestamp(1, 0),
        retrieved_at=timestamp(1, 8),
        available_to_model_at=timestamp(1, 9),
        enabled=True,
        canonical_domain="example.test",
    )


def ingestion_values(**changes: object) -> dict[str, object]:
    values: dict[str, object] = {
        "requested_evidence_id": "evidence-1",
        "canonical_evidence_id": "evidence-1",
        "source_id": "synthetic-source",
        "source_version_id": "synthetic-source-v1",
        "adapter_name": "synthetic-fixture",
        "adapter_version": "1",
        "requested_uses_json": '["internal_research","raw_storage"]',
        "envelope_hash": "a" * 64,
        "inserted_at": "2026-01-01T12:00:00.000000+00:00",
    }
    values.update(changes)
    return values


def insert_rows(
    connection: sqlite3.Connection,
    table: str,
    *rows: dict[str, object],
    replace_existing: bool = False,
) -> None:
    columns = tuple(rows[0])
    placeholders = "(" + ", ".join("?" for _ in columns) + ")"
    operation = "INSERT OR REPLACE" if replace_existing else "INSERT"
    connection.execute(
        f"{operation} INTO {table} ({', '.join(columns)}) VALUES "
        + ", ".join(placeholders for _ in rows),
        tuple(row[column] for row in rows for column in columns),
    )


def schema_snapshot(connection: sqlite3.Connection) -> dict[str, tuple[object, ...]]:
    return {
        str(row[1]): tuple(row)
        for row in connection.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY name"
        )
    }


class IngestionMigrationTests(unittest.TestCase):
    def setUp(self) -> None:
        migration_patch = patch.object(migrations, "MIGRATIONS", migrations.MIGRATIONS[:3])
        migration_patch.start()
        self.addCleanup(migration_patch.stop)
        self.connection = sqlite3.connect(":memory:")
        self.connection.execute("PRAGMA foreign_keys = ON")
        self.addCleanup(self.connection.close)

    def apply_v2(self) -> None:
        with patch.object(migrations, "MIGRATIONS", migrations.MIGRATIONS[:2]):
            apply_migrations(self.connection)

    @staticmethod
    def deny_ledger_insert(
        action: int,
        table: str | None,
        column: str | None,
        database: str | None,
        trigger: str | None,
    ) -> int:
        if action == sqlite3.SQLITE_INSERT and table == "schema_migrations":
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    def test_fresh_schema_and_repeated_migration_ledger_are_stable(self) -> None:
        apply_migrations(self.connection)
        columns = {
            row[1]: row
            for row in self.connection.execute("PRAGMA table_info(ingestion_records)")
        }
        self.assertEqual(set(columns), set(ingestion_values()))
        self.assertTrue(all(row[3] == 1 for row in columns.values()))
        self.assertEqual(columns["requested_evidence_id"][5], 1)
        foreign_keys = {
            (row[2], row[3], row[4], row[6])
            for row in self.connection.execute(
                "PRAGMA foreign_key_list(ingestion_records)"
            )
        }
        self.assertEqual(
            foreign_keys,
            {
                (
                    "evidence_records", "canonical_evidence_id",
                    "evidence_id", "RESTRICT",
                ),
                ("source_definitions", "source_id", "source_id", "RESTRICT"),
                (
                    "source_definitions", "source_version_id",
                    "source_version_id", "RESTRICT",
                ),
            },
        )
        for index, expected in (
            ("idx_ingestion_canonical_evidence", ["canonical_evidence_id"]),
            ("idx_ingestion_source_version", ["source_id", "source_version_id"]),
        ):
            self.assertEqual(
                [
                    row[2]
                    for row in self.connection.execute(f"PRAGMA index_info({index})")
                ],
                expected,
            )
        ledger = self.connection.execute(
            "SELECT * FROM schema_migrations ORDER BY version"
        ).fetchall()
        self.assertEqual(
            [row[:2] for row in ledger],
            [
                (1, "initial_point_in_time_repository"),
                (2, "source_registry"),
                (3, "deterministic_ingestion"),
            ],
        )
        schema = schema_snapshot(self.connection)
        apply_migrations(self.connection)
        apply_migrations(self.connection)
        self.assertEqual(schema_snapshot(self.connection), schema)
        self.assertEqual(
            self.connection.execute(
                "SELECT * FROM schema_migrations ORDER BY version"
            ).fetchall(),
            ledger,
        )

    def test_v2_upgrade_preserves_existing_schema_audit_rows_and_hashes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "version-two.sqlite3"
            with patch.object(migrations, "MIGRATIONS", migrations.MIGRATIONS[:2]):
                with SQLiteResearchRepository(database) as repo:
                    repo.append_source_definition(make_source())
                    append_legacy_evidence(repo, make_evidence("evidence-1"))
                    append_legacy_evidence(
                        repo,
                        make_evidence(
                            "evidence-2", available_at=timestamp(2),
                            parent_evidence_id="evidence-1",
                            relation=LineageRelation.CORRECTION,
                        ),
                    )
                    repo.append_event(make_event("event-1", ("evidence-1",)))
                    repo.append_event(make_event(
                        "event-2", ("evidence-2",), available_at=timestamp(2, 13),
                        parent_event_id="event-1",
                        relation=LineageRelation.CORRECTION,
                    ))
                    repo.append_causal_edge(make_edge())
                    repo.append_scenario_set(make_scenarios())
                    repo.append_forecast(make_forecast())
                    self.assertEqual(repo.schema_version, 2)
            with closing(sqlite3.connect(database)) as connection:
                original_schema = schema_snapshot(connection)
                original_rows = {
                    name: connection.execute(
                        f"SELECT * FROM {name} ORDER BY rowid"
                    ).fetchall()
                    for name, row in original_schema.items()
                    if row[0] == "table"
                }
                self.assertTrue(all(original_rows.values()))
            with SQLiteResearchRepository(database) as repo:
                self.assertEqual(repo.schema_version, 3)
                self.assertEqual(
                    repo.get_source_version("synthetic-source-v1"), make_source()
                )
                self.assertEqual(len(repo.list_evidence()), 2)
                self.assertEqual(len(repo.list_events()), 2)
                self.assertEqual(len(repo.list_causal_edges()), 1)
                self.assertEqual(len(repo.list_scenarios()), 3)
                self.assertEqual(len(repo.list_forecasts()), 1)
            with closing(sqlite3.connect(database)) as connection:
                upgraded_schema = schema_snapshot(connection)
                self.assertEqual(
                    {name: upgraded_schema[name] for name in original_schema},
                    original_schema,
                )
                for table, expected in original_rows.items():
                    with self.subTest(table=table):
                        query = f"SELECT * FROM {table}"
                        if table == "schema_migrations":
                            query += " WHERE version <= 2"
                        self.assertEqual(
                            connection.execute(query + " ORDER BY rowid").fetchall(),
                            expected,
                        )
                self.assertEqual(
                    connection.execute("SELECT * FROM ingestion_records").fetchall(),
                    [],
                )

    def test_failed_v3_rolls_back_new_table_and_existing_table_guards(self) -> None:
        self.apply_v2()
        baseline = schema_snapshot(self.connection)
        ledger = self.connection.execute("SELECT * FROM schema_migrations").fetchall()
        self.connection.set_authorizer(self.deny_ledger_insert)
        try:
            with self.assertRaises(sqlite3.DatabaseError):
                apply_migrations(self.connection)
        finally:
            self.connection.set_authorizer(None)
        self.assertFalse(self.connection.in_transaction)
        self.assertEqual(schema_snapshot(self.connection), baseline)
        self.assertEqual(
            self.connection.execute("SELECT * FROM schema_migrations").fetchall(),
            ledger,
        )
        apply_migrations(self.connection)
        self.assertIn("ingestion_records", schema_snapshot(self.connection))

    def test_v3_success_and_failure_preserve_caller_transaction_ownership(self) -> None:
        self.apply_v2()
        self.connection.execute("CREATE TABLE caller_records (value TEXT)")
        for should_fail in (True, False):
            with self.subTest(should_fail=should_fail):
                self.connection.execute("INSERT INTO caller_records VALUES ('pending')")
                if should_fail:
                    self.connection.set_authorizer(self.deny_ledger_insert)
                    try:
                        with self.assertRaises(sqlite3.DatabaseError):
                            apply_migrations(self.connection)
                    finally:
                        self.connection.set_authorizer(None)
                    self.assertNotIn(
                        "ingestion_records", schema_snapshot(self.connection)
                    )
                else:
                    apply_migrations(self.connection)
                    self.assertIn("ingestion_records", schema_snapshot(self.connection))
                self.assertTrue(self.connection.in_transaction)
                self.assertEqual(
                    self.connection.execute("SELECT * FROM caller_records").fetchall(),
                    [("pending",)],
                )
                self.connection.rollback()
                self.assertNotIn("ingestion_records", schema_snapshot(self.connection))
                self.assertEqual(
                    self.connection.execute(
                        "SELECT version FROM schema_migrations ORDER BY version"
                    ).fetchall(),
                    [(1,), (2,)],
                )


class IngestionDatabaseGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = SQLiteResearchRepository()
        self.connection = self.repo._connection
        self.addCleanup(self.repo.close)
        self.source = make_source()
        self.repo.append_source_definition(self.source)
        self.repo.append_evidence(make_evidence("evidence-1"))
        self.repo.append_evidence(make_evidence("evidence-2"))

    def rows(self, table: str = "ingestion_records") -> list[tuple[object, ...]]:
        return [
            tuple(row)
            for row in self.connection.execute(f"SELECT * FROM {table} ORDER BY rowid")
        ]

    def test_canonical_and_alias_provenance_do_not_duplicate_content(self) -> None:
        canonical = ingestion_values()
        alias = ingestion_values(
            requested_evidence_id="duplicate-alias", envelope_hash="b" * 64
        )
        insert_rows(self.connection, "ingestion_records", canonical, alias)
        self.assertEqual(len(self.rows()), 2)
        self.assertEqual(len(self.rows("evidence_records")), 2)
        rows = self.connection.execute(
            "SELECT i.requested_evidence_id, e.raw_content, e.available_to_model_at "
            "FROM ingestion_records AS i JOIN evidence_records AS e "
            "ON i.canonical_evidence_id = e.evidence_id "
            "ORDER BY i.requested_evidence_id"
        ).fetchall()
        self.assertEqual(rows[0][1:], rows[1][1:])

    def test_update_delete_and_replace_cannot_change_ingestion_records(self) -> None:
        self.connection.execute("PRAGMA recursive_triggers = OFF")
        insert_rows(self.connection, "ingestion_records", ingestion_values())
        original = self.rows()
        for statement in (
            "UPDATE ingestion_records SET adapter_version = 'changed'",
            "DELETE FROM ingestion_records",
        ):
            with self.subTest(statement=statement):
                with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                    self.connection.execute(statement)
                self.assertEqual(self.rows(), original)
        with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
            insert_rows(
                self.connection, "ingestion_records",
                ingestion_values(envelope_hash="c" * 64), replace_existing=True,
            )
        self.assertEqual(self.rows(), original)

    def test_all_ingestion_fields_are_required(self) -> None:
        for field in ingestion_values():
            with self.subTest(field=field):
                with self.assertRaises(sqlite3.IntegrityError):
                    insert_rows(
                        self.connection, "ingestion_records",
                        ingestion_values(**{field: None}),
                    )
                self.assertEqual(self.rows(), [])

    def test_references_must_exist_even_with_deferred_foreign_keys(self) -> None:
        self.connection.execute("PRAGMA defer_foreign_keys = ON")
        for changes in (
            {"requested_evidence_id": "missing", "canonical_evidence_id": "missing"},
            {"source_id": "missing-source"},
            {"source_version_id": "missing-version"},
        ):
            with self.subTest(changes=changes):
                with self.assertRaisesRegex(sqlite3.IntegrityError, "already exist"):
                    insert_rows(
                        self.connection, "ingestion_records",
                        ingestion_values(**changes),
                    )
                self.assertEqual(self.rows(), [])

    def test_alias_requires_preexisting_canonical_self_row(self) -> None:
        canonical = ingestion_values()
        alias = ingestion_values(requested_evidence_id="duplicate-alias")
        for rows in ((alias,), (alias, canonical)):
            with self.subTest(count=len(rows)):
                with self.assertRaisesRegex(
                    sqlite3.IntegrityError, "canonical provenance"
                ):
                    insert_rows(self.connection, "ingestion_records", *rows)
                self.assertEqual(self.rows(), [])
        insert_rows(self.connection, "ingestion_records", canonical, alias)
        self.assertEqual(len(self.rows()), 2)

    def test_alias_provenance_must_match_the_canonical_self_row(self) -> None:
        self.repo.append_source_definition(make_source("other-source"))
        self.repo.append_source_definition(replace(
            self.source, source_version_id="synthetic-source-v2",
            supersedes_source_version_id=self.source.source_version_id,
        ))
        insert_rows(self.connection, "ingestion_records", ingestion_values())
        original = self.rows()
        for changes in (
            {"source_id": "other-source", "source_version_id": "other-source-v1"},
            {"source_version_id": "synthetic-source-v2"},
            {"adapter_name": "other-adapter"},
            {"adapter_version": "other-version"},
            {"requested_uses_json": '["raw_storage"]'},
        ):
            with self.subTest(changes=changes):
                with self.assertRaisesRegex(
                    sqlite3.IntegrityError, "canonical provenance"
                ):
                    insert_rows(
                        self.connection, "ingestion_records",
                        ingestion_values(
                            requested_evidence_id="duplicate-alias", **changes
                        ),
                    )
                self.assertEqual(self.rows(), original)

    def test_existing_evidence_identifier_cannot_be_hijacked_as_alias(self) -> None:
        insert_rows(self.connection, "ingestion_records", ingestion_values())
        original = self.rows("evidence_records")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "alias cannot replace"):
            insert_rows(
                self.connection, "ingestion_records",
                ingestion_values(requested_evidence_id="evidence-2"),
            )
        self.assertEqual(self.rows("evidence_records"), original)
        self.assertEqual(len(self.rows()), 1)

    def test_evidence_insert_cannot_claim_an_existing_ingestion_alias(self) -> None:
        insert_rows(
            self.connection, "ingestion_records", ingestion_values(),
            ingestion_values(requested_evidence_id="duplicate-alias"),
        )
        original = self.rows("evidence_records")
        candidate = dict(self.connection.execute(
            "SELECT * FROM evidence_records WHERE evidence_id = 'evidence-1'"
        ).fetchone())
        candidate.update(
            evidence_id="duplicate-alias", document_family_id="different-family"
        )
        for replace_existing in (False, True):
            with self.subTest(replace_existing=replace_existing):
                with self.assertRaisesRegex(sqlite3.IntegrityError, "reserved"):
                    insert_rows(
                        self.connection, "evidence_records", candidate,
                        replace_existing=replace_existing,
                    )
                self.assertEqual(self.rows("evidence_records"), original)

    def test_evidence_replace_cannot_overwrite_id_or_family_content(self) -> None:
        self.connection.execute("PRAGMA recursive_triggers = OFF")
        original = self.rows("evidence_records")
        original_record = dict(self.connection.execute(
            "SELECT * FROM evidence_records WHERE evidence_id = 'evidence-1'"
        ).fetchone())
        for has_receipt in (False, True):
            if has_receipt:
                insert_rows(self.connection, "ingestion_records", ingestion_values())
            for changes in (
                {"title": "Attempted ID rewrite", "document_family_id": "new-family"},
                {"evidence_id": "replacement-id", "title": "Attempted family rewrite"},
            ):
                with self.subTest(has_receipt=has_receipt, changes=changes):
                    with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                        insert_rows(
                            self.connection, "evidence_records",
                            {**original_record, **changes}, replace_existing=True,
                        )
                    self.assertEqual(self.rows("evidence_records"), original)

    def test_lineage_replace_and_late_lineage_after_receipt_are_rejected(self) -> None:
        self.connection.execute("PRAGMA recursive_triggers = OFF")
        lineage = {
            "child_evidence_id": "evidence-2",
            "parent_evidence_id": "evidence-1",
            "relation": "correction",
            "available_to_model_at": "2026-01-01T12:00:00.000000+00:00",
        }
        insert_rows(self.connection, "evidence_lineage", lineage)
        original = self.rows("evidence_lineage")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
            insert_rows(
                self.connection, "evidence_lineage",
                {**lineage, "relation": "update"}, replace_existing=True,
            )
        self.assertEqual(self.rows("evidence_lineage"), original)
        insert_rows(self.connection, "ingestion_records", ingestion_values())
        with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
            insert_rows(self.connection, "evidence_lineage", {
                **lineage, "child_evidence_id": "evidence-1",
                "parent_evidence_id": "evidence-2",
            })
        self.assertEqual(self.rows("evidence_lineage"), original)

    def test_multirow_invalid_alias_rolls_back_prior_valid_receipt(self) -> None:
        with self.assertRaisesRegex(sqlite3.IntegrityError, "canonical provenance"):
            insert_rows(
                self.connection, "ingestion_records", ingestion_values(),
                ingestion_values(
                    requested_evidence_id="duplicate-alias", adapter_version="wrong"
                ),
            )
        self.assertEqual(self.rows(), [])


if __name__ == "__main__":
    unittest.main()
