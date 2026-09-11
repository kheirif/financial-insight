from __future__ import annotations

from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from itertools import combinations
from pathlib import Path
import sqlite3
import tempfile
from threading import Barrier
import unittest
from zoneinfo import ZoneInfo

from causal_investment_engine import (
    LicenseClass,
    SourceDefinition,
    SourceTier,
    SourceType,
    SourceUse,
)
from causal_investment_engine.repository import (
    AppendResult,
    ImmutableRecordConflict,
    PointInTimeIntegrityError,
    ReferentialIntegrityError,
    SQLiteResearchRepository,
)
from causal_investment_engine.repository.serialization import immutable_record_hash


def timestamp(day: int, hour: int = 12) -> datetime:
    return datetime(2026, 1, day, hour, tzinfo=timezone.utc)


def make_source(source_id: str = "synthetic-ir") -> SourceDefinition:
    return SourceDefinition(
        source_id=source_id,
        source_version_id=f"{source_id}-v1",
        source_name="Synthetic 半導体 IR",
        source_tier=SourceTier.PRIMARY,
        source_type=SourceType.COMPANY_IR,
        is_primary=True,
        license_class=LicenseClass.SYNTHETIC,
        allowed_uses=(SourceUse.RAW_STORAGE, SourceUse.INTERNAL_RESEARCH),
        license_reference="synthetic-policy-reference-v1",
        redistribution_constraints="Synthetic fixtures only; attribution required",
        cadence="event-driven",
        active_from=timestamp(1),
        active_until=timestamp(10),
        retrieved_at=timestamp(2, 10),
        available_to_model_at=timestamp(2),
        enabled=True,
        canonical_domain="semiconductor.example.test",
        provider="synthetic-provider",
    )


def make_revision(
    parent: SourceDefinition,
    version_id: str = "synthetic-ir-v2",
    *,
    day: int = 3,
) -> SourceDefinition:
    return replace(
        parent,
        source_version_id=version_id,
        supersedes_source_version_id=parent.source_version_id,
        retrieved_at=timestamp(day, 10),
        available_to_model_at=timestamp(day),
    )


class SourceRegistryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "source-registry.sqlite3"
        self.repo = SQLiteResearchRepository(self.db_path)

    def tearDown(self) -> None:
        self.repo.close()
        self.temp_dir.cleanup()

    def test_full_records_round_trip_and_retry_after_reopen(self) -> None:
        original = make_source()
        revision = replace(
            make_revision(original),
            source_name="Synthetic revised source",
            source_tier=SourceTier.HIGH_TRUST_NEWS,
            source_type=SourceType.NEWS_PROVIDER,
            is_primary=False,
            license_class=LicenseClass.PERMISSION_REQUIRED,
            allowed_uses=(),
            license_reference="synthetic-policy-reference-v2",
            redistribution_constraints="All uses require permission",
            cadence="daily",
            active_from=timestamp(1, 1),
            active_until=None,
            enabled=False,
            canonical_domain=None,
            provider="synthetic-provider-v2",
        )
        for record in (original, revision):
            result = self.repo.append_source_definition(record)
            self.assertEqual(result.record_id, record.source_version_id)
            self.assertTrue(result.inserted)
            self.assertIsNone(result.duplicate_of)
        self.repo.close()
        self.repo = SQLiteResearchRepository(self.db_path)
        self.assertEqual(
            self.repo.list_source_definitions(original.source_id),
            (original, revision),
        )
        for record in (original, revision):
            with self.subTest(version_id=record.source_version_id):
                restored = self.repo.get_source_version(record.source_version_id)
                self.assertEqual(restored, record)
                self.assertEqual(
                    immutable_record_hash(restored), immutable_record_hash(record)
                )
                for retry in (record, restored):
                    result = self.repo.append_source_definition(retry)
                    self.assertFalse(result.inserted)
                    self.assertEqual(result.record_id, record.source_version_id)
        self.assertEqual(
            self.repo.get_source_definition(original.source_id), revision
        )

    def test_all_license_classes_and_permission_subsets_are_preserved(self) -> None:
        uses = tuple(SourceUse)
        subsets = tuple(
            subset
            for size in range(len(uses) + 1)
            for subset in combinations(uses, size)
        )
        tiers = tuple(SourceTier)
        source_types = tuple(SourceType)
        for license_class in LicenseClass:
            for index, allowed_uses in enumerate(subsets):
                with self.subTest(license_class=license_class, uses=allowed_uses):
                    tier = tiers[index % len(tiers)]
                    record = replace(
                        make_source(f"synthetic-{license_class.value}-{index}"),
                        license_class=license_class,
                        allowed_uses=allowed_uses,
                        source_type=source_types[index % len(source_types)],
                        source_tier=tier,
                        is_primary=tier is SourceTier.PRIMARY,
                    )
                    self.repo.append_source_definition(record)
                    restored = self.repo.get_source_version(record.source_version_id)
                    self.assertEqual(restored, record)
                    self.assertIs(restored.license_class, license_class)
                    self.assertIs(restored.source_type, record.source_type)
                    self.assertIs(restored.source_tier, tier)
                    self.assertIs(type(restored.is_primary), bool)
                    self.assertIs(type(restored.enabled), bool)
                    self.assertIsInstance(restored.allowed_uses, tuple)
                    self.assertEqual(restored.allowed_uses, record.allowed_uses)
                    self.assertEqual(
                        immutable_record_hash(restored), immutable_record_hash(record)
                    )

    def test_optional_provider_and_domain_values_round_trip(self) -> None:
        for index, changes in enumerate(
            ({"provider": None}, {"canonical_domain": None})
        ):
            with self.subTest(changes=changes):
                record = replace(make_source(f"synthetic-locator-{index}"), **changes)
                self.repo.append_source_definition(record)
                self.assertEqual(
                    self.repo.get_source_version(record.source_version_id), record
                )

    def test_changed_payload_cannot_reuse_a_version_id(self) -> None:
        original = make_source()
        self.repo.append_source_definition(original)
        for changes in (
            {"source_name": "Changed synthetic name"},
            {"allowed_uses": ()},
            {"license_class": LicenseClass.LICENSED},
            {"enabled": False},
            {"source_id": "another-synthetic-source"},
        ):
            with self.subTest(changes=changes):
                with self.assertRaises(ImmutableRecordConflict):
                    self.repo.append_source_definition(replace(original, **changes))
                self.assertEqual(
                    self.repo.list_source_definitions(original.source_id), (original,)
                )

    def test_competing_roots_and_stale_parent_revisions_are_rejected(self) -> None:
        original = make_source()
        revision = make_revision(original)
        self.repo.append_source_definition(original)
        self.repo.append_source_definition(revision)
        competing_root = replace(original, source_version_id="synthetic-other-root")
        stale_revision = make_revision(original, "synthetic-stale-revision", day=4)
        for record in (competing_root, stale_revision):
            with self.subTest(version_id=record.source_version_id):
                with self.assertRaises(ImmutableRecordConflict):
                    self.repo.append_source_definition(record)
                self.assertIsNone(
                    self.repo.get_source_version(record.source_version_id)
                )
        self.assertEqual(
            self.repo.list_source_definitions(original.source_id),
            (original, revision),
        )

    def test_missing_and_cross_source_parents_are_rejected(self) -> None:
        original = make_source()
        other = make_source("other-synthetic-source")
        self.repo.append_source_definition(original)
        self.repo.append_source_definition(other)
        for parent_id in ("missing-policy-version", other.source_version_id):
            with self.subTest(parent_id=parent_id):
                invalid = replace(
                    make_revision(original), supersedes_source_version_id=parent_id
                )
                with self.assertRaises(ReferentialIntegrityError):
                    self.repo.append_source_definition(invalid)
                self.assertIsNone(
                    self.repo.get_source_version(invalid.source_version_id)
                )
        self.assertEqual(
            self.repo.list_source_definitions(original.source_id), (original,)
        )
        self.assertEqual(self.repo.list_source_definitions(other.source_id), (other,))

    def test_child_cannot_backdate_retrieval_or_model_availability(self) -> None:
        original = make_source()
        self.repo.append_source_definition(original)
        for changes in (
            {
                "retrieved_at": original.retrieved_at - timedelta(microseconds=1),
                "available_to_model_at": original.available_to_model_at,
            },
            {
                "retrieved_at": original.retrieved_at,
                "available_to_model_at": (
                    original.available_to_model_at - timedelta(microseconds=1)
                ),
            },
        ):
            with self.subTest(changes=changes):
                with self.assertRaises(PointInTimeIntegrityError):
                    self.repo.append_source_definition(
                        replace(make_revision(original), **changes)
                    )
        self.assertEqual(
            self.repo.list_source_definitions(original.source_id), (original,)
        )

    def test_equal_timestamps_use_lineage_to_order_the_chain(self) -> None:
        original = replace(make_source(), source_version_id="z-root")
        second = replace(
            original,
            source_version_id="a-second",
            supersedes_source_version_id=original.source_version_id,
        )
        third = replace(
            second,
            source_version_id="m-third",
            supersedes_source_version_id=second.source_version_id,
        )
        for record in (original, second, third):
            self.repo.append_source_definition(record)
        for cutoff in (None, original.available_to_model_at):
            with self.subTest(cutoff=cutoff):
                self.assertEqual(
                    self.repo.list_source_definitions(original.source_id, as_of=cutoff),
                    (original, second, third),
                )
                self.assertEqual(
                    self.repo.get_source_definition(original.source_id, as_of=cutoff),
                    third,
                )
        self.assertFalse(self.repo.append_source_definition(original).inserted)
        self.assertFalse(self.repo.append_source_definition(second).inserted)

    def test_historical_queries_use_inclusive_model_availability(self) -> None:
        original = make_source()
        revised = replace(
            make_revision(original),
            allowed_uses=(),
            license_class=LicenseClass.PERMISSION_REQUIRED,
            active_from=timestamp(1, 1),
        )
        self.repo.append_source_definition(original)
        self.repo.append_source_definition(revised)
        for cutoff in (
            original.active_from,
            original.retrieved_at,
            original.available_to_model_at - timedelta(microseconds=1),
        ):
            with self.subTest(cutoff=cutoff):
                self.assertIsNone(
                    self.repo.get_source_definition(original.source_id, as_of=cutoff)
                )
                self.assertIsNone(
                    self.repo.get_source_version(
                        original.source_version_id, as_of=cutoff
                    )
                )
                self.assertEqual(
                    self.repo.list_source_definitions(original.source_id, as_of=cutoff),
                    (),
                )
        for cutoff in (
            original.available_to_model_at,
            revised.retrieved_at,
            revised.available_to_model_at - timedelta(microseconds=1),
        ):
            with self.subTest(cutoff=cutoff):
                self.assertEqual(
                    self.repo.get_source_definition(original.source_id, as_of=cutoff),
                    original,
                )
                self.assertIsNone(
                    self.repo.get_source_version(
                        revised.source_version_id, as_of=cutoff
                    )
                )
                self.assertEqual(
                    self.repo.list_source_definitions(original.source_id, as_of=cutoff),
                    (original,),
                )
        cutoff = revised.available_to_model_at
        self.assertEqual(
            self.repo.get_source_definition(original.source_id, as_of=cutoff), revised
        )
        self.assertEqual(
            self.repo.get_source_version(revised.source_version_id, as_of=cutoff),
            revised,
        )
        self.assertEqual(
            self.repo.get_source_version(original.source_version_id, as_of=cutoff),
            original,
        )
        self.assertEqual(
            self.repo.list_source_definitions(original.source_id, as_of=cutoff),
            (original, revised),
        )

    def test_ineligible_policy_remains_latest_without_falling_back(self) -> None:
        for index, changes in enumerate(
            (
                {"enabled": False},
                {"active_from": timestamp(1), "active_until": timestamp(2)},
                {"active_from": timestamp(20), "active_until": None},
            )
        ):
            with self.subTest(changes=changes):
                original = make_source(f"synthetic-ineligible-{index}")
                revised = replace(
                    make_revision(original, f"synthetic-ineligible-{index}-v2"),
                    **changes,
                )
                self.repo.append_source_definition(original)
                self.repo.append_source_definition(revised)
                for cutoff in (None, revised.available_to_model_at):
                    self.assertEqual(
                        self.repo.get_source_definition(
                            original.source_id, as_of=cutoff
                        ),
                        revised,
                    )
                    self.assertEqual(
                        self.repo.get_source_version(
                            revised.source_version_id, as_of=cutoff
                        ),
                        revised,
                    )
                    self.assertEqual(
                        self.repo.list_source_definitions(
                            original.source_id, as_of=cutoff
                        ),
                        (original, revised),
                    )

    def test_source_histories_are_isolated(self) -> None:
        first = make_source("synthetic-first")
        second = make_source("synthetic-second")
        revised = make_revision(first)
        for record in (first, second, revised):
            self.repo.append_source_definition(record)
        self.assertEqual(self.repo.get_source_definition(first.source_id), revised)
        self.assertEqual(self.repo.get_source_definition(second.source_id), second)
        self.assertEqual(
            self.repo.list_source_definitions(first.source_id), (first, revised)
        )
        self.assertEqual(self.repo.list_source_definitions(second.source_id), (second,))

    def test_dst_cutoffs_distinguish_same_clock_time_in_each_fold(self) -> None:
        zone = ZoneInfo("America/New_York")
        first_pass = datetime(2026, 11, 1, 1, 30, tzinfo=zone, fold=0)
        second_pass = datetime(2026, 11, 1, 1, 30, tzinfo=zone, fold=1)
        original = replace(
            make_source(),
            retrieved_at=datetime(2026, 11, 1, 1, 0, tzinfo=zone, fold=0),
            available_to_model_at=first_pass,
        )
        revised = replace(
            make_revision(original),
            retrieved_at=datetime(2026, 11, 1, 1, 0, tzinfo=zone, fold=1),
            available_to_model_at=second_pass,
        )
        self.repo.append_source_definition(original)
        self.repo.append_source_definition(revised)
        for cutoff in (
            first_pass,
            datetime(2026, 11, 1, 1, 45, tzinfo=zone, fold=0),
            datetime(2026, 11, 1, 1, 15, tzinfo=zone, fold=1),
        ):
            with self.subTest(cutoff=cutoff):
                self.assertEqual(
                    self.repo.get_source_definition(original.source_id, as_of=cutoff),
                    original,
                )
                self.assertIsNone(
                    self.repo.get_source_version(
                        revised.source_version_id, as_of=cutoff
                    )
                )
        for cutoff in (
            second_pass,
            second_pass.astimezone(timezone.utc),
            second_pass.astimezone(timezone(timedelta(hours=5, minutes=30))),
        ):
            with self.subTest(cutoff=cutoff):
                self.assertEqual(
                    self.repo.get_source_definition(original.source_id, as_of=cutoff),
                    revised,
                )
                self.assertEqual(
                    self.repo.list_source_definitions(original.source_id, as_of=cutoff),
                    (original, revised),
                )

    def test_unknown_sources_and_versions_return_empty_results(self) -> None:
        for cutoff in (None, timestamp(3)):
            with self.subTest(cutoff=cutoff):
                self.assertIsNone(
                    self.repo.get_source_definition("missing-source", as_of=cutoff)
                )
                self.assertIsNone(
                    self.repo.get_source_version("missing-version", as_of=cutoff)
                )
                self.assertEqual(
                    self.repo.list_source_definitions("missing-source", as_of=cutoff),
                    (),
                )

    def test_queries_reject_empty_or_nontext_identifiers(self) -> None:
        for query in (
            self.repo.get_source_definition,
            self.repo.get_source_version,
            self.repo.list_source_definitions,
        ):
            for identifier in ("", " \t\n", None, 123):
                with self.subTest(query=query.__name__, identifier=identifier):
                    with self.assertRaises(ValueError):
                        query(identifier)

    def test_naive_cutoffs_are_rejected_even_for_unknown_identifiers(self) -> None:
        source = make_source()
        self.repo.append_source_definition(source)
        for query, known_id in (
            (self.repo.get_source_definition, source.source_id),
            (self.repo.get_source_version, source.source_version_id),
            (self.repo.list_source_definitions, source.source_id),
        ):
            for identifier in (known_id, "missing-id"):
                with self.subTest(query=query.__name__, identifier=identifier):
                    with self.assertRaisesRegex(ValueError, "timezone-aware"):
                        query(identifier, as_of=timestamp(3).replace(tzinfo=None))

    def test_append_acquires_write_transaction_before_querying(self) -> None:
        statements: list[str] = []
        self.repo._connection.set_trace_callback(statements.append)
        try:
            self.repo.append_source_definition(make_source())
        finally:
            self.repo._connection.set_trace_callback(None)
        self.assertEqual(statements[0].strip().upper(), "BEGIN IMMEDIATE")
        self.assertEqual(statements[-1].strip().upper(), "COMMIT")
        self.assertTrue(
            any(sql.lstrip().upper().startswith("SELECT") for sql in statements)
        )

    def test_failure_after_insert_rolls_back_every_write(self) -> None:
        original = make_source()
        revision = make_revision(original)
        self.repo.append_source_definition(original)
        connection = self.repo._connection
        connection.execute("CREATE TABLE synthetic_markers(value TEXT NOT NULL)")
        connection.execute(
            """
            CREATE TEMP TRIGGER synthetic_source_failure
            AFTER INSERT ON source_definitions
            BEGIN
                INSERT INTO synthetic_markers(value) VALUES ('trigger-write');
                SELECT RAISE(FAIL, 'synthetic failure after source insertion');
            END
            """
        )
        with self.assertRaisesRegex(sqlite3.IntegrityError, "synthetic failure"):
            self.repo.append_source_definition(revision)
        self.assertFalse(connection.in_transaction)
        self.assertEqual(
            connection.execute("SELECT * FROM synthetic_markers").fetchall(), []
        )
        self.assertEqual(
            self.repo.list_source_definitions(original.source_id), (original,)
        )
        connection.execute("DROP TRIGGER synthetic_source_failure")
        self.assertTrue(self.repo.append_source_definition(revision).inserted)

    def test_nested_success_and_failure_preserve_callers_pending_work(self) -> None:
        original = make_source()
        revision = make_revision(original)
        self.repo.append_source_definition(original)
        connection = self.repo._connection
        connection.execute("CREATE TABLE synthetic_markers(value TEXT NOT NULL)")
        connection.execute("BEGIN")
        connection.execute(
            "INSERT INTO synthetic_markers(value) VALUES ('caller-write')"
        )
        with self.assertRaises(ImmutableRecordConflict):
            self.repo.append_source_definition(replace(original, enabled=False))
        self.assertTrue(connection.in_transaction)
        self.assertTrue(self.repo.append_source_definition(revision).inserted)
        self.assertTrue(connection.in_transaction)
        self.assertEqual(
            connection.execute("SELECT value FROM synthetic_markers").fetchone()[0],
            "caller-write",
        )
        with closing(sqlite3.connect(self.db_path)) as observer:
            self.assertEqual(
                observer.execute("SELECT * FROM synthetic_markers").fetchall(), []
            )
            self.assertEqual(
                observer.execute(
                    "SELECT COUNT(*) FROM source_definitions"
                ).fetchone()[0],
                1,
            )
        connection.rollback()
        self.assertEqual(
            self.repo.list_source_definitions(original.source_id), (original,)
        )
        self.assertEqual(
            connection.execute("SELECT * FROM synthetic_markers").fetchall(), []
        )

    def test_nested_failure_after_insert_rolls_back_only_the_append(self) -> None:
        original = make_source()
        revision = make_revision(original)
        self.repo.append_source_definition(original)
        connection = self.repo._connection
        connection.execute("CREATE TABLE synthetic_markers(value TEXT NOT NULL)")
        connection.execute(
            """
            CREATE TEMP TRIGGER synthetic_source_failure
            AFTER INSERT ON source_definitions
            BEGIN
                INSERT INTO synthetic_markers(value) VALUES ('trigger-write');
                SELECT RAISE(FAIL, 'synthetic nested failure');
            END
            """
        )
        connection.execute("BEGIN")
        connection.execute(
            "INSERT INTO synthetic_markers(value) VALUES ('caller-write')"
        )
        with self.assertRaisesRegex(sqlite3.IntegrityError, "synthetic nested failure"):
            self.repo.append_source_definition(revision)
        self.assertTrue(connection.in_transaction)
        self.assertEqual(
            [
                row[0]
                for row in connection.execute("SELECT value FROM synthetic_markers")
            ],
            ["caller-write"],
        )
        self.assertEqual(
            self.repo.list_source_definitions(original.source_id), (original,)
        )
        connection.commit()
        with closing(sqlite3.connect(self.db_path)) as observer:
            self.assertEqual(
                observer.execute("SELECT value FROM synthetic_markers").fetchall(),
                [("caller-write",)],
            )

    def test_sqlite_automatic_rollback_preserves_the_original_failure(self) -> None:
        original = make_source()
        self.repo.append_source_definition(original)
        connection = self.repo._connection
        connection.execute("CREATE TABLE synthetic_markers(value TEXT NOT NULL)")
        connection.execute(
            """
            CREATE TEMP TRIGGER synthetic_source_rollback
            BEFORE INSERT ON source_definitions
            BEGIN
                SELECT RAISE(ROLLBACK, 'source automatic rollback');
            END
            """
        )
        connection.execute("BEGIN")
        connection.execute(
            "INSERT INTO synthetic_markers(value) VALUES ('caller-write')"
        )
        with self.assertRaisesRegex(
            sqlite3.IntegrityError, "source automatic rollback"
        ):
            self.repo.append_source_definition(make_revision(original))
        # RAISE(ROLLBACK) necessarily removes the caller's entire transaction;
        # savepoint cleanup must not mask that failure with a second exception.
        self.assertFalse(connection.in_transaction)
        self.assertEqual(
            connection.execute("SELECT * FROM synthetic_markers").fetchall(), []
        )
        self.assertEqual(
            self.repo.list_source_definitions(original.source_id), (original,)
        )

    def test_concurrent_exact_retries_insert_one_version(self) -> None:
        record = make_source()
        ready = Barrier(2)

        def append() -> AppendResult:
            with SQLiteResearchRepository(self.db_path) as repo:
                ready.wait(timeout=10)
                return repo.append_source_definition(record)

        with ThreadPoolExecutor(max_workers=2) as workers:
            futures = [workers.submit(append) for _ in range(2)]
            results = [future.result(timeout=15) for future in futures]
        self.assertEqual(sorted(result.inserted for result in results), [False, True])
        self.assertTrue(
            all(result.record_id == record.source_version_id for result in results)
        )
        self.assertEqual(self.repo.list_source_definitions(record.source_id), (record,))

    def test_concurrent_competing_revisions_produce_one_tail(self) -> None:
        original = make_source()
        self.repo.append_source_definition(original)
        ready = Barrier(2)
        candidates = (
            make_revision(original, "synthetic-candidate-a"),
            make_revision(original, "synthetic-candidate-b"),
        )

        def append(record: SourceDefinition) -> AppendResult | ImmutableRecordConflict:
            with SQLiteResearchRepository(self.db_path) as repo:
                ready.wait(timeout=10)
                try:
                    return repo.append_source_definition(record)
                except ImmutableRecordConflict as exc:
                    return exc

        with ThreadPoolExecutor(max_workers=2) as workers:
            futures = [workers.submit(append, record) for record in candidates]
            results = [future.result(timeout=15) for future in futures]
        winners = [result for result in results if isinstance(result, AppendResult)]
        conflicts = [
            result for result in results if isinstance(result, ImmutableRecordConflict)
        ]
        self.assertEqual(len(winners), 1)
        self.assertEqual(len(conflicts), 1)
        self.assertTrue(winners[0].inserted)
        winner = next(
            record
            for record in candidates
            if record.source_version_id == winners[0].record_id
        )
        self.assertEqual(
            self.repo.list_source_definitions(original.source_id), (original, winner)
        )
        self.assertEqual(self.repo.get_source_definition(original.source_id), winner)


if __name__ == "__main__":
    unittest.main()
