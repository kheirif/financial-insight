from __future__ import annotations

from contextlib import closing
from dataclasses import fields
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from causal_investment_engine.contracts import (
    LicenseClass,
    LineageRelation,
    SourceDefinition,
    SourceTier,
    SourceType,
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


def source_values(**changes: object) -> dict[str, object]:
    values: dict[str, object] = {
        "source_id": "synthetic-source",
        "source_version_id": "synthetic-policy-v1",
        "source_name": "Synthetic Semiconductor IR",
        "source_tier": "primary",
        "source_type": "company_ir",
        "is_primary": 1,
        "license_class": "synthetic",
        "allowed_uses_json": '["internal_research","raw_storage"]',
        "license_reference": "synthetic-fixture-policy",
        "redistribution_constraints": "Synthetic fixture; no redistribution",
        "cadence": "event_driven",
        "active_from": "2026-01-01T08:00:00.000000+00:00",
        "retrieved_at": "2026-01-01T09:00:00.000000+00:00",
        "available_to_model_at": "2026-01-01T10:00:00.000000+00:00",
        "enabled": 1,
        "canonical_domain": "semiconductor.example.test",
        "provider": None,
        "active_until": "2026-01-01T20:00:00.000000+00:00",
        "supersedes_source_version_id": None,
        "record_hash": "synthetic-direct-sql-fixture-hash",
        "inserted_at": "2026-01-01T10:00:00.000000+00:00",
    }
    values.update(changes)
    return values


def insert_sources(
    connection: sqlite3.Connection,
    *rows: dict[str, object],
    replace_existing: bool = False,
) -> None:
    columns = tuple(rows[0])
    placeholders = "(" + ", ".join("?" for _ in columns) + ")"
    operation = "INSERT OR REPLACE" if replace_existing else "INSERT"
    connection.execute(
        f"{operation} INTO source_definitions ({', '.join(columns)}) VALUES "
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


class SourceRegistryMigrationTests(unittest.TestCase):
    def setUp(self) -> None:
        # These fixtures exercise the v1-to-v2 upgrade independently of later migrations.
        migration_patch = patch.object(migrations, "MIGRATIONS", migrations.MIGRATIONS[:2])
        migration_patch.start()
        self.addCleanup(migration_patch.stop)
        self.connection = sqlite3.connect(":memory:")
        self.connection.execute("PRAGMA foreign_keys = ON")
        self.addCleanup(self.connection.close)

    def apply_v1(self) -> None:
        with patch.object(migrations, "MIGRATIONS", migrations.MIGRATIONS[:1]):
            apply_migrations(self.connection)

    def assert_source_table_absent(self) -> None:
        self.assertIsNone(
            self.connection.execute(
                "SELECT name FROM sqlite_master WHERE name = 'source_definitions'"
            ).fetchone()
        )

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

    def test_fresh_schema_has_version_two_and_matching_source_columns(self) -> None:
        apply_migrations(self.connection)
        self.assertEqual(
            self.connection.execute(
                "SELECT version, name FROM schema_migrations ORDER BY version"
            ).fetchall(),
            [(1, "initial_point_in_time_repository"), (2, "source_registry")],
        )
        expected_columns = {
            "allowed_uses_json" if field.name == "allowed_uses" else field.name
            for field in fields(SourceDefinition)
        } | {"record_hash", "inserted_at"}
        actual_columns = {
            row[1]
            for row in self.connection.execute("PRAGMA table_info(source_definitions)")
        }
        self.assertEqual(actual_columns, expected_columns)
        self.assertEqual(
            [
                row[2]
                for row in self.connection.execute(
                    "PRAGMA index_info(idx_source_definitions_available)"
                )
            ],
            ["source_id", "available_to_model_at"],
        )

    def test_reapplying_migrations_preserves_schema_and_ledger(self) -> None:
        apply_migrations(self.connection)
        schema = schema_snapshot(self.connection)
        ledger = self.connection.execute(
            "SELECT * FROM schema_migrations ORDER BY version"
        ).fetchall()
        for _ in range(2):
            apply_migrations(self.connection)
        self.assertEqual(schema_snapshot(self.connection), schema)
        self.assertEqual(
            self.connection.execute(
                "SELECT * FROM schema_migrations ORDER BY version"
            ).fetchall(),
            ledger,
        )

    def test_v1_upgrade_preserves_every_existing_audit_table_and_row(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "version-one.sqlite3"
            with patch.object(migrations, "MIGRATIONS", migrations.MIGRATIONS[:1]):
                with SQLiteResearchRepository(database) as repo:
                    append_legacy_evidence(repo, make_evidence("evidence-1"))
                    append_legacy_evidence(
                        repo,
                        make_evidence(
                            "evidence-2",
                            available_at=timestamp(2),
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
                    self.assertEqual(repo.schema_version, 1)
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
                self.assertEqual(repo.schema_version, 2)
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
                            query += " WHERE version = 1"
                        query += " ORDER BY rowid"
                        self.assertEqual(connection.execute(query).fetchall(), expected)
                self.assertEqual(
                    connection.execute("SELECT * FROM source_definitions").fetchall(),
                    [],
                )

    def test_failed_v2_ledger_write_rolls_back_schema_and_allows_retry(self) -> None:
        self.apply_v1()
        baseline = schema_snapshot(self.connection)
        ledger = self.connection.execute("SELECT * FROM schema_migrations").fetchall()
        self.connection.set_authorizer(self.deny_ledger_insert)
        try:
            with self.assertRaises(sqlite3.DatabaseError):
                apply_migrations(self.connection)
        finally:
            self.connection.set_authorizer(None)
        self.assertFalse(self.connection.in_transaction)
        self.assert_source_table_absent()
        self.assertEqual(schema_snapshot(self.connection), baseline)
        self.assertEqual(
            self.connection.execute("SELECT * FROM schema_migrations").fetchall(),
            ledger,
        )
        apply_migrations(self.connection)
        self.assertEqual(
            self.connection.execute(
                "SELECT version FROM schema_migrations ORDER BY version"
            ).fetchall(),
            [(1,), (2,)],
        )

    def test_successful_v2_does_not_commit_caller_transaction(self) -> None:
        self.apply_v1()
        self.connection.execute("CREATE TABLE caller_records (value TEXT)")
        self.connection.execute("INSERT INTO caller_records VALUES ('pending')")
        apply_migrations(self.connection)
        self.assertTrue(self.connection.in_transaction)
        self.assertIn("source_definitions", schema_snapshot(self.connection))
        self.connection.rollback()
        self.assert_source_table_absent()
        self.assertEqual(
            self.connection.execute("SELECT * FROM caller_records").fetchall(), []
        )
        self.assertEqual(
            self.connection.execute("SELECT version FROM schema_migrations").fetchall(),
            [(1,)],
        )

    def test_failed_v2_preserves_caller_transaction(self) -> None:
        self.apply_v1()
        self.connection.execute("CREATE TABLE caller_records (value TEXT)")
        self.connection.execute("INSERT INTO caller_records VALUES ('pending')")
        self.connection.set_authorizer(self.deny_ledger_insert)
        try:
            with self.assertRaises(sqlite3.DatabaseError):
                apply_migrations(self.connection)
        finally:
            self.connection.set_authorizer(None)
        self.assertTrue(self.connection.in_transaction)
        self.assert_source_table_absent()
        self.assertEqual(
            self.connection.execute("SELECT * FROM caller_records").fetchall(),
            [("pending",)],
        )
        self.connection.commit()
        apply_migrations(self.connection)
        self.assertIn("source_definitions", schema_snapshot(self.connection))


class SourceRegistryDatabaseGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.connection = sqlite3.connect(":memory:")
        self.connection.execute("PRAGMA foreign_keys = ON")
        apply_migrations(self.connection)
        self.addCleanup(self.connection.close)

    def rows(self) -> list[tuple[object, ...]]:
        return self.connection.execute(
            "SELECT * FROM source_definitions ORDER BY source_version_id"
        ).fetchall()

    def test_all_declared_classifications_are_supported(self) -> None:
        for field, members in (
            ("source_tier", SourceTier),
            ("source_type", SourceType),
            ("license_class", LicenseClass),
        ):
            for member in members:
                with self.subTest(field=field, member=member):
                    identity = f"synthetic-{field}-{member.value}"
                    changes: dict[str, object] = {field: member.value}
                    if field == "source_tier":
                        changes["is_primary"] = int(member is SourceTier.PRIMARY)
                    insert_sources(self.connection, source_values(
                        source_id=identity, source_version_id=identity, **changes
                    ))

    def test_invalid_classifications_flags_and_required_fields(self) -> None:
        cases = (
            {"source_tier": "unknown"},
            {"source_type": "unknown"},
            {"license_class": "unknown"},
            {"is_primary": 2},
            {"enabled": -1},
            {"is_primary": 0},
            {"source_tier": "specialist", "is_primary": 1},
            {"canonical_domain": None, "provider": None},
            {"source_version_id": None},
            {"source_id": None},
            {"record_hash": None},
            {"inserted_at": None},
            {"allowed_uses_json": None},
        )
        for changes in cases:
            with self.subTest(changes=changes):
                with self.assertRaises(sqlite3.IntegrityError):
                    insert_sources(self.connection, source_values(**changes))
                self.assertEqual(self.rows(), [])

    def test_source_timestamp_constraints_are_enforced(self) -> None:
        values = source_values()
        for changes in (
            {"available_to_model_at": values["active_from"]},
            {"active_until": values["active_from"]},
            {"active_until": "2026-01-01T07:00:00.000000+00:00"},
        ):
            with self.subTest(changes=changes):
                with self.assertRaises(sqlite3.IntegrityError):
                    insert_sources(self.connection, source_values(**changes))
        insert_sources(self.connection, source_values(
            active_until=None, available_to_model_at=values["retrieved_at"]
        ))
        self.assertEqual(len(self.rows()), 1)

    def test_update_and_delete_are_blocked(self) -> None:
        insert_sources(self.connection, source_values())
        original = self.rows()
        for statement in (
            "UPDATE source_definitions SET enabled = 0",
            "DELETE FROM source_definitions",
        ):
            with self.subTest(statement=statement):
                with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                    self.connection.execute(statement)
                self.assertEqual(self.rows(), original)

    def test_insert_or_replace_cannot_rewrite_version_root_or_child(self) -> None:
        # REPLACE must be blocked even when its implicit deletes do not fire
        # the append-only DELETE trigger.
        self.connection.execute("PRAGMA recursive_triggers = OFF")
        root = source_values()
        child = source_values(
            source_version_id="synthetic-policy-v2",
            supersedes_source_version_id=root["source_version_id"],
            enabled=0,
        )
        insert_sources(self.connection, root, child)
        original = self.rows()
        replacements = (
            source_values(source_name="Attempted rewrite"),
            source_values(source_version_id="replacement-root"),
            source_values(
                source_version_id="replacement-child",
                supersedes_source_version_id=root["source_version_id"],
            ),
        )
        for candidate in replacements:
            with self.subTest(version=candidate["source_version_id"]):
                with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                    insert_sources(self.connection, candidate, replace_existing=True)
                self.assertEqual(self.rows(), original)

    def test_parent_must_exist_for_same_source_and_cannot_reference_self(self) -> None:
        insert_sources(self.connection, source_values())
        for candidate in (
            source_values(
                source_id="different-source", source_version_id="cross-source-child",
                supersedes_source_version_id="synthetic-policy-v1",
            ),
            source_values(
                source_version_id="orphan-child",
                supersedes_source_version_id="missing-parent",
            ),
            source_values(
                source_version_id="self-child",
                supersedes_source_version_id="self-child",
            ),
        ):
            with self.subTest(version=candidate["source_version_id"]):
                with self.assertRaises(sqlite3.IntegrityError):
                    insert_sources(self.connection, candidate)
        self.assertEqual(len(self.rows()), 1)

    def test_parent_knowledge_order_and_equal_timestamps(self) -> None:
        root = source_values()
        insert_sources(self.connection, root)
        for changes in (
            {"retrieved_at": root["active_from"]},
            {"available_to_model_at": root["retrieved_at"]},
        ):
            with self.subTest(changes=changes):
                with self.assertRaisesRegex(
                    sqlite3.IntegrityError, "precede its parent"
                ):
                    insert_sources(self.connection, source_values(
                        source_version_id="synthetic-policy-v2",
                        supersedes_source_version_id=root["source_version_id"],
                        **changes,
                    ))
                self.assertEqual(len(self.rows()), 1)
        insert_sources(self.connection, source_values(
            source_version_id="synthetic-policy-v2",
            supersedes_source_version_id=root["source_version_id"],
        ))
        self.assertEqual(len(self.rows()), 2)

    def test_multirow_forward_and_cyclic_references_are_atomic(self) -> None:
        root = source_values()
        child = source_values(
            source_version_id="synthetic-policy-v2",
            supersedes_source_version_id=root["source_version_id"],
        )
        cyclic_root = source_values(
            supersedes_source_version_id=child["source_version_id"]
        )
        missing_parent = source_values(
            source_version_id="orphan-version",
            supersedes_source_version_id="missing-parent",
        )
        for rows in (
            (child, root),
            (cyclic_root, child),
            (root, child, missing_parent),
        ):
            with self.subTest(versions=[row["source_version_id"] for row in rows]):
                with self.assertRaisesRegex(sqlite3.IntegrityError, "already exist"):
                    insert_sources(self.connection, *rows)
                self.assertEqual(self.rows(), [])
        insert_sources(self.connection, root, child)
        self.assertEqual(len(self.rows()), 2)


if __name__ == "__main__":
    unittest.main()
