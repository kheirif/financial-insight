from __future__ import annotations

import sqlite3
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from causal_investment_engine.repository import migrations
from causal_investment_engine.repository.migrations import Migration, apply_migrations


class MigrationAtomicityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.connection = sqlite3.connect(":memory:")
        self.addCleanup(self.connection.close)

    def table_exists(self, name: str) -> bool:
        return self.connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (name,),
        ).fetchone() is not None

    def test_failed_ddl_migration_rolls_back_and_can_be_retried(self) -> None:
        migration = Migration(
            version=1,
            name="ddl_failure",
            statements=(
                "CREATE TABLE migration_probe (value TEXT NOT NULL)",
                "CREATE INDEX probe_value ON migration_probe(value)",
            ),
        )
        # Fail the ledger write after all DDL succeeds, without changing the
        # migration between the failed attempt and its retry.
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

        with patch.object(migrations, "MIGRATIONS", (migration,)):
            self.connection.set_authorizer(deny_ledger_insert)
            with self.assertRaises(sqlite3.DatabaseError):
                apply_migrations(self.connection)
            self.connection.set_authorizer(None)

            self.assertFalse(self.table_exists("migration_probe"))
            self.assertEqual(
                self.connection.execute("SELECT version FROM schema_migrations").fetchall(),
                [],
            )
            self.assertFalse(self.connection.in_transaction)

            apply_migrations(self.connection)
            apply_migrations(self.connection)
            self.assertTrue(self.table_exists("migration_probe"))
            self.assertEqual(
                self.connection.execute("SELECT version FROM schema_migrations").fetchall(),
                [(1,)],
            )
            self.assertFalse(self.connection.in_transaction)

    def test_failed_upgrade_preserves_previous_version_and_records(self) -> None:
        initial = Migration(
            version=1,
            name="initial",
            statements=(
                "CREATE TABLE migration_probe (value TEXT NOT NULL)",
                "INSERT INTO migration_probe VALUES ('persisted')",
            ),
        )
        failed_upgrade = Migration(
            version=2,
            name="failed_upgrade",
            statements=(
                "CREATE TABLE upgrade_probe (value TEXT NOT NULL)",
                "INSERT INTO migration_probe VALUES ('must roll back')",
                "INSERT INTO missing_table VALUES ('failure')",
            ),
        )
        with patch.object(migrations, "MIGRATIONS", (initial, failed_upgrade)):
            with self.assertRaises(sqlite3.OperationalError):
                apply_migrations(self.connection)

        self.assertFalse(self.table_exists("upgrade_probe"))
        self.assertEqual(
            self.connection.execute("SELECT value FROM migration_probe").fetchall(),
            [("persisted",)],
        )
        self.assertEqual(
            self.connection.execute("SELECT version FROM schema_migrations").fetchall(),
            [(1,)],
        )

    def test_failed_commit_rolls_back_migration_and_allows_retry(self) -> None:
        migration = Migration(
            version=1,
            name="commit_failure",
            statements=("CREATE TABLE commit_probe (value TEXT)",),
        )
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "research.sqlite3"
            writer = sqlite3.connect(database, timeout=0.01)
            reader = sqlite3.connect(database, timeout=0.01)
            try:
                with patch.object(migrations, "MIGRATIONS", ()):
                    apply_migrations(writer)
                reader.execute("BEGIN")
                reader.execute("SELECT * FROM schema_migrations").fetchall()
                with patch.object(migrations, "MIGRATIONS", (migration,)):
                    with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                        apply_migrations(writer)
                    self.assertFalse(writer.in_transaction)
                    self.assertIsNone(
                        writer.execute(
                            "SELECT 1 FROM sqlite_master WHERE name = 'commit_probe'"
                        ).fetchone()
                    )
                    self.assertEqual(
                        writer.execute("SELECT * FROM schema_migrations").fetchall(),
                        [],
                    )
                    reader.rollback()
                    apply_migrations(writer)
                    self.assertFalse(writer.in_transaction)
                    self.assertEqual(
                        writer.execute("SELECT version FROM schema_migrations").fetchall(),
                        [(1,)],
                    )
            finally:
                reader.close()
                writer.close()

    def test_migration_does_not_commit_caller_transaction(self) -> None:
        self.connection.execute("CREATE TABLE caller_records (value TEXT)")
        self.connection.execute("INSERT INTO caller_records VALUES ('pending')")
        migration = Migration(
            version=1,
            name="nested",
            statements=("CREATE TABLE nested_probe (value TEXT)",),
        )
        with patch.object(migrations, "MIGRATIONS", (migration,)):
            apply_migrations(self.connection)

        self.assertTrue(self.connection.in_transaction)
        self.assertTrue(self.table_exists("nested_probe"))
        self.connection.rollback()
        self.assertFalse(self.table_exists("nested_probe"))
        self.assertEqual(
            self.connection.execute("SELECT value FROM caller_records").fetchall(),
            [],
        )

    def test_failed_migration_does_not_rollback_caller_work(self) -> None:
        self.connection.execute("CREATE TABLE caller_records (value TEXT)")
        self.connection.execute("INSERT INTO caller_records VALUES ('pending')")
        migration = Migration(
            version=1,
            name="nested_failure",
            statements=(
                "CREATE TABLE nested_probe (value TEXT)",
                "INSERT INTO missing_table VALUES ('failure')",
            ),
        )
        with patch.object(migrations, "MIGRATIONS", (migration,)):
            with self.assertRaises(sqlite3.OperationalError):
                apply_migrations(self.connection)

        self.assertTrue(self.connection.in_transaction)
        self.assertFalse(self.table_exists("nested_probe"))
        self.assertEqual(
            self.connection.execute("SELECT value FROM caller_records").fetchall(),
            [("pending",)],
        )
        self.connection.commit()


if __name__ == "__main__":
    unittest.main()
