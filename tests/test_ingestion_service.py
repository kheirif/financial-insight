from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from itertools import combinations
from pathlib import Path
import sqlite3
import tempfile
from threading import Barrier
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

from causal_investment_engine import (
    EvidenceRecord,
    EvidenceStatus,
    IngestionEnvelope,
    IngestionPolicyError,
    IngestionService,
    LicenseClass,
    LineageRelation,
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
    RepositoryError,
    SQLiteResearchRepository,
)
from causal_investment_engine.repository.serialization import immutable_record_hash


def timestamp(day: int, hour: int = 12) -> datetime:
    return datetime(2026, 1, day, hour, tzinfo=timezone.utc)


def make_source(source_id: str = "synthetic-ir") -> SourceDefinition:
    return SourceDefinition(
        source_id=source_id,
        source_version_id=f"{source_id}-policy-v1",
        source_name="Synthetic 半導体 IR",
        source_tier=SourceTier.PRIMARY,
        source_type=SourceType.COMPANY_IR,
        is_primary=True,
        license_class=LicenseClass.SYNTHETIC,
        allowed_uses=tuple(SourceUse),
        license_reference="synthetic-policy-reference-v1",
        redistribution_constraints="Explicitly permitted synthetic uses only",
        cadence="event-driven",
        active_from=timestamp(1, 0),
        active_until=timestamp(31),
        retrieved_at=timestamp(1, 8),
        available_to_model_at=timestamp(1, 9),
        enabled=True,
        canonical_domain="semiconductor.example.test",
        provider="synthetic-provider",
    )


def make_envelope(
    source: SourceDefinition,
    evidence_id: str = "synthetic-evidence-v1",
) -> IngestionEnvelope:
    return IngestionEnvelope(
        evidence_id=evidence_id,
        source_id=source.source_id,
        source_version_id=source.source_version_id,
        document_family_id=f"{source.source_id}:releases:synthetic-1",
        evidence_status=EvidenceStatus.REPORTED,
        title="Synthetic capacity announcement",
        raw_content="  Synthetic 半導体 café e\u0301 🧪\r\nSecond line\n\t ",
        first_published_at=timestamp(2, 8),
        last_updated_at=timestamp(2, 9),
        retrieved_at=timestamp(2, 10),
        available_to_model_at=timestamp(2, 11),
        adapter_name="synthetic-ir-adapter",
        adapter_version="fixture-v1",
        requested_uses=(SourceUse.RAW_STORAGE, SourceUse.INTERNAL_RESEARCH),
        canonical_url="https://semiconductor.example.test/releases/synthetic-1",
        provider_record_id="synthetic-provider-record-1",
        language="ja",
        metadata_json=(
            '{ "fixture": true, "provenance": {"batch": "半導体-1"}, '
            '"source_name": "Untrusted metadata name", "source_tier": "social" }'
        ),
    )


def make_revision(
    parent: IngestionEnvelope,
    evidence_id: str = "synthetic-evidence-v2",
    *,
    day: int = 3,
) -> IngestionEnvelope:
    return replace(
        parent,
        evidence_id=evidence_id,
        raw_content=f"Synthetic corrected content for {evidence_id}.\n",
        last_updated_at=timestamp(day, 9),
        retrieved_at=timestamp(day, 10),
        available_to_model_at=timestamp(day, 11),
        parent_evidence_id=parent.evidence_id,
        lineage_relation=LineageRelation.CORRECTION,
    )


def evidence_from(
    envelope: IngestionEnvelope, source: SourceDefinition
) -> EvidenceRecord:
    return EvidenceRecord(
        evidence_id=envelope.evidence_id,
        document_family_id=envelope.document_family_id,
        source_name=source.source_name,
        source_tier=source.source_tier,
        evidence_status=envelope.evidence_status,
        title=envelope.title,
        raw_content=envelope.raw_content,
        content_hash=EvidenceRecord.sha256(envelope.raw_content),
        first_published_at=envelope.first_published_at,
        last_updated_at=envelope.last_updated_at,
        retrieved_at=envelope.retrieved_at,
        available_to_model_at=envelope.available_to_model_at,
        canonical_url=envelope.canonical_url,
        provider_record_id=envelope.provider_record_id,
        parent_evidence_id=envelope.parent_evidence_id,
        lineage_relation=envelope.lineage_relation,
        language=envelope.language,
        metadata_json=envelope.metadata_json,
    )


class IngestionServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "ingestion.sqlite3"
        self.repo = SQLiteResearchRepository(self.db_path)
        self.source = make_source()
        self.repo.append_source_definition(self.source)
        self.service = IngestionService(self.repo)

    def tearDown(self) -> None:
        self.repo.close()
        self.temp_dir.cleanup()

    def assert_policy_rejected(
        self,
        envelope: IngestionEnvelope,
        error: type[RepositoryError] = IngestionPolicyError,
    ) -> None:
        with patch.object(
            EvidenceRecord, "sha256", side_effect=AssertionError("hashed too soon")
        ):
            with self.assertRaises(error):
                self.service.ingest(envelope)
        self.assertIsNone(self.repo.get_evidence(envelope.evidence_id))
        self.assertIsNone(self.repo.get_ingestion_envelope(envelope.evidence_id))

    def test_content_and_all_provenance_round_trip_without_network(self) -> None:
        envelope = make_envelope(self.source)
        expected = evidence_from(envelope, self.source)
        with (
            patch("socket.create_connection", side_effect=AssertionError("network")),
            patch("urllib.request.urlopen", side_effect=AssertionError("network")),
        ):
            result = self.service.ingest(envelope)
        self.assertEqual(result, AppendResult(envelope.evidence_id, inserted=True))
        self.repo.close()
        self.repo = SQLiteResearchRepository(self.db_path)
        self.service = IngestionService(self.repo)
        restored = self.repo.get_ingestion_envelope(envelope.evidence_id)
        evidence = self.repo.get_evidence(result.record_id)
        self.assertEqual(restored, envelope)
        self.assertEqual(evidence, expected)
        self.assertEqual(
            immutable_record_hash(restored), immutable_record_hash(envelope)
        )
        self.assertEqual(
            immutable_record_hash(evidence), immutable_record_hash(expected)
        )
        self.assertFalse(self.repo.append_ingestion(envelope).inserted)
        self.assertEqual(len(self.repo.list_evidence()), 1)

    def test_optional_fields_and_adapter_family_namespace_are_preserved(self) -> None:
        envelope = replace(
            make_envelope(self.source),
            document_family_id="synthetic-ir:opaque/provider/key?version-family=1",
            canonical_url=None,
            last_updated_at=None,
        )
        self.service.ingest(envelope)
        self.assertEqual(
            self.repo.get_ingestion_envelope(envelope.evidence_id), envelope
        )
        self.assertEqual(
            self.repo.get_evidence(envelope.evidence_id),
            evidence_from(envelope, self.source),
        )

    def test_duplicate_aliases_preserve_submitted_ids_and_one_canonical_record(
        self,
    ) -> None:
        envelope = make_envelope(self.source)
        alias = replace(envelope, evidence_id="synthetic-alias")
        self.assertTrue(self.service.ingest(envelope).inserted)
        result = self.service.ingest(alias)
        self.assertEqual(
            result,
            AppendResult(
                record_id=envelope.evidence_id,
                inserted=False,
                duplicate_of=envelope.evidence_id,
            ),
        )
        self.repo.close()
        self.repo = SQLiteResearchRepository(self.db_path)
        self.service = IngestionService(self.repo)
        self.assertEqual(self.service.ingest(alias), result)
        self.assertEqual(self.repo.get_ingestion_envelope(alias.evidence_id), alias)
        self.assertEqual(
            self.repo.get_ingestion_envelope(envelope.evidence_id), envelope
        )
        self.assertIsNone(self.repo.get_evidence(alias.evidence_id))
        self.assertEqual(len(self.repo.list_evidence()), 1)

    def test_each_successful_requested_id_is_immutable(self) -> None:
        original = make_envelope(self.source)
        alias = replace(original, evidence_id="synthetic-alias")
        for envelope in (original, alias):
            self.service.ingest(envelope)
        for envelope in (original, alias):
            for changes in (
                {"title": "Changed title"},
                {"raw_content": "Changed content"},
                {"adapter_version": "changed-adapter"},
                {"document_family_id": "synthetic-ir:different-family"},
            ):
                with self.subTest(evidence_id=envelope.evidence_id, changes=changes):
                    with self.assertRaises(ImmutableRecordConflict):
                        self.service.ingest(replace(envelope, **changes))
                    self.assertEqual(
                        self.repo.get_ingestion_envelope(envelope.evidence_id), envelope
                    )
        self.assertEqual(len(self.repo.list_evidence()), 1)

    def test_direct_evidence_append_cannot_reuse_an_ingestion_alias(self) -> None:
        original = make_envelope(self.source)
        alias = replace(original, evidence_id="synthetic-protected-alias")
        other = replace(
            make_envelope(self.source, "synthetic-other-canonical"),
            document_family_id="synthetic-ir:another-family",
            raw_content="Synthetic second canonical document.",
        )
        for envelope in (original, alias, other):
            self.service.ingest(envelope)
        for canonical in (original, other):
            with self.subTest(canonical=canonical.evidence_id):
                conflicting = replace(
                    evidence_from(canonical, self.source), evidence_id=alias.evidence_id
                )
                with self.assertRaises(ImmutableRecordConflict):
                    self.repo.append_evidence(conflicting)
        self.assertEqual(self.repo.get_ingestion_envelope(alias.evidence_id), alias)
        self.assertIsNone(self.repo.get_evidence(alias.evidence_id))
        self.assertEqual(len(self.repo.list_evidence()), 2)

    def test_identical_content_with_changed_envelope_metadata_conflicts(self) -> None:
        original = make_envelope(self.source)
        self.service.ingest(original)
        for index, changes in enumerate(
            (
                {"adapter_name": "another-adapter"},
                {"adapter_version": "fixture-v2"},
                {"requested_uses": (SourceUse.RAW_STORAGE,)},
                {"metadata_json": "{}"},
                {"language": "en"},
                {"title": "Another title"},
                {"canonical_url": "https://semiconductor.example.test/another"},
                {"provider_record_id": "another-provider-id"},
                {"evidence_status": EvidenceStatus.CONFIRMED},
                {"last_updated_at": None},
                {"retrieved_at": timestamp(2, 9)},
                {"available_to_model_at": timestamp(2, 12)},
            )
        ):
            with self.subTest(changes=changes):
                envelope = replace(
                    original, evidence_id=f"synthetic-conflict-{index}", **changes
                )
                with self.assertRaises(ImmutableRecordConflict):
                    self.service.ingest(envelope)
                self.assertIsNone(
                    self.repo.get_ingestion_envelope(envelope.evidence_id)
                )
        self.assertEqual(len(self.repo.list_evidence()), 1)

    def test_identical_content_cannot_change_source_or_policy_pin(self) -> None:
        original = make_envelope(self.source)
        self.service.ingest(original)
        other = make_source("synthetic-other")
        self.repo.append_source_definition(other)
        with self.assertRaises(ImmutableRecordConflict):
            self.service.ingest(
                replace(
                    original,
                    evidence_id="synthetic-other-source-copy",
                    source_id=other.source_id,
                    source_version_id=other.source_version_id,
                )
            )
        policy = replace(
            self.source,
            source_version_id="synthetic-policy-v2",
            supersedes_source_version_id=self.source.source_version_id,
        )
        self.repo.append_source_definition(policy)
        with self.assertRaises(ImmutableRecordConflict):
            self.service.ingest(
                replace(
                    original,
                    evidence_id="synthetic-other-policy-copy",
                    source_version_id=policy.source_version_id,
                )
            )
        self.assertEqual(len(self.repo.list_evidence()), 1)

    def test_exact_retries_survive_later_or_equal_time_revocation(self) -> None:
        for index, available in enumerate(
            (timestamp(4), self.source.available_to_model_at)
        ):
            with self.subTest(revoked_at=available):
                source = make_source(f"synthetic-retry-{index}")
                self.repo.append_source_definition(source)
                original = make_envelope(source, f"synthetic-original-{index}")
                alias = replace(original, evidence_id=f"synthetic-alias-{index}")
                self.service.ingest(original)
                alias_result = self.service.ingest(alias)
                revoked = replace(
                    source,
                    source_version_id=f"synthetic-revoked-{index}",
                    supersedes_source_version_id=source.source_version_id,
                    available_to_model_at=available,
                    enabled=False,
                    allowed_uses=(),
                )
                self.repo.append_source_definition(revoked)
                with patch.object(
                    EvidenceRecord, "sha256", side_effect=AssertionError("retry hash")
                ):
                    self.assertFalse(self.service.ingest(original).inserted)
                    self.assertEqual(self.service.ingest(alias), alias_result)
                with self.assertRaises(ImmutableRecordConflict):
                    self.service.ingest(replace(alias, adapter_version="changed"))
                if index == 1:
                    self.assert_policy_rejected(
                        replace(original, evidence_id="synthetic-new-after-revocation")
                    )

    def test_every_requested_permission_must_be_explicitly_allowed(self) -> None:
        uses = tuple(SourceUse)
        allowed_sets = tuple(
            values
            for count in range(len(uses) + 1)
            for values in combinations(uses, count)
        )
        requested_sets = tuple(
            values for values in allowed_sets if SourceUse.RAW_STORAGE in values
        )
        for index, allowed in enumerate(allowed_sets):
            source = replace(
                make_source(f"synthetic-permissions-{index}"), allowed_uses=allowed
            )
            self.repo.append_source_definition(source)
            for request_index, requested in enumerate(requested_sets):
                with self.subTest(allowed=allowed, requested=requested):
                    envelope = replace(
                        make_envelope(source, f"synthetic-use-{index}-{request_index}"),
                        document_family_id=(
                            f"{source.source_id}:release-{request_index}"
                        ),
                        requested_uses=requested,
                    )
                    if set(requested) <= set(allowed):
                        self.assertTrue(self.service.ingest(envelope).inserted)
                        self.assertEqual(
                            self.repo.get_ingestion_envelope(envelope.evidence_id),
                            envelope,
                        )
                    else:
                        self.assert_policy_rejected(envelope)

    def test_license_class_does_not_grant_implicit_permissions(self) -> None:
        for license_class in LicenseClass:
            with self.subTest(license_class=license_class):
                source = replace(
                    make_source(f"synthetic-license-{license_class.value}"),
                    license_class=license_class,
                    allowed_uses=(),
                )
                self.repo.append_source_definition(source)
                self.assert_policy_rejected(
                    make_envelope(source, f"synthetic-denied-{license_class.value}")
                )

    def test_disabled_and_out_of_window_policies_fail_before_content_hashing(
        self,
    ) -> None:
        for index, changes in enumerate(
            (
                {"enabled": False},
                {"active_from": timestamp(2, 11)},
                {"active_until": timestamp(2, 10)},
                {"active_until": timestamp(2, 11)},
            )
        ):
            with self.subTest(changes=changes):
                source = replace(make_source(f"synthetic-window-{index}"), **changes)
                self.repo.append_source_definition(source)
                self.assert_policy_rejected(make_envelope(source))
        self.assertEqual(self.repo.list_evidence(), ())

    def test_window_start_and_policy_availability_are_inclusive(self) -> None:
        source = replace(
            make_source("synthetic-boundary"),
            active_from=timestamp(2, 10),
            available_to_model_at=timestamp(2, 10),
            active_until=timestamp(2, 11) + timedelta(microseconds=1),
        )
        self.repo.append_source_definition(source)
        envelope = make_envelope(source)
        self.assertLess(envelope.first_published_at, source.active_from)
        self.assertTrue(self.service.ingest(envelope).inserted)

    def test_missing_and_cross_source_policy_pins_fail_before_hashing(self) -> None:
        envelope = make_envelope(self.source)
        for changes in (
            {"source_version_id": "missing-policy"},
            {"source_id": "missing-source"},
        ):
            with self.subTest(changes=changes):
                self.assert_policy_rejected(
                    replace(envelope, **changes), ReferentialIntegrityError
                )

    def test_policy_must_be_available_at_retrieval(self) -> None:
        source = replace(
            make_source("synthetic-late-policy"),
            available_to_model_at=timestamp(2, 10) + timedelta(microseconds=1),
        )
        self.repo.append_source_definition(source)
        self.assert_policy_rejected(
            make_envelope(source), PointInTimeIntegrityError
        )

    def test_pin_must_remain_latest_at_retrieval_and_availability(self) -> None:
        for index, policy_available in enumerate(
            (
                timestamp(2, 9),
                timestamp(2, 10) + timedelta(minutes=30),
                timestamp(2, 11),
                timestamp(1, 9),
            )
        ):
            with self.subTest(policy_available=policy_available):
                source = make_source(f"synthetic-stale-{index}")
                self.repo.append_source_definition(source)
                newer = replace(
                    source,
                    source_version_id=f"synthetic-new-policy-{index}",
                    supersedes_source_version_id=source.source_version_id,
                    available_to_model_at=policy_available,
                )
                self.repo.append_source_definition(newer)
                self.assert_policy_rejected(make_envelope(source))

    def test_future_policy_cannot_contaminate_historical_ingestion(self) -> None:
        newer = replace(
            self.source,
            source_version_id="synthetic-future-revocation",
            supersedes_source_version_id=self.source.source_version_id,
            available_to_model_at=timestamp(3),
            enabled=False,
            allowed_uses=(),
            active_from=timestamp(1),
        )
        self.repo.append_source_definition(newer)
        envelope = make_envelope(self.source)
        self.assertTrue(self.service.ingest(envelope).inserted)
        self.assertEqual(
            self.repo.get_ingestion_envelope(envelope.evidence_id), envelope
        )

    def test_revisions_preserve_original_content_and_explicit_lineage(self) -> None:
        original = make_envelope(self.source)
        correction = make_revision(original)
        denial = replace(
            make_revision(original, "synthetic-denial"),
            evidence_status=EvidenceStatus.DENIED,
            lineage_relation=LineageRelation.DENIAL,
        )
        for envelope in (original, correction, denial):
            self.assertTrue(self.service.ingest(envelope).inserted)
            self.assertEqual(
                self.repo.get_ingestion_envelope(envelope.evidence_id), envelope
            )
            self.assertEqual(
                self.repo.get_evidence(envelope.evidence_id),
                evidence_from(envelope, self.source),
            )
        self.assertEqual(len(self.repo.list_evidence()), 3)
        self.assertEqual(
            self.repo.get_evidence(original.evidence_id).raw_content,
            original.raw_content,
        )

    def test_changed_family_content_requires_explicit_parent(self) -> None:
        original = make_envelope(self.source)
        self.service.ingest(original)
        unlinked = replace(
            make_revision(original), parent_evidence_id=None, lineage_relation=None
        )
        with self.assertRaises(ImmutableRecordConflict):
            self.service.ingest(unlinked)
        self.assertEqual(len(self.repo.list_evidence()), 1)
        self.assertIsNone(self.repo.get_ingestion_envelope(unlinked.evidence_id))

    def test_parent_must_be_canonical_and_belong_to_same_family_and_source(
        self,
    ) -> None:
        original = make_envelope(self.source)
        alias = replace(original, evidence_id="synthetic-parent-alias")
        other_source = make_source("synthetic-other")
        self.repo.append_source_definition(other_source)
        other_family = replace(
            original,
            evidence_id="synthetic-other-family",
            document_family_id="synthetic-ir:other-family",
        )
        for envelope in (original, alias, other_family):
            self.service.ingest(envelope)
        for index, changes in enumerate(
            (
                {"parent_evidence_id": "missing-parent"},
                {"parent_evidence_id": alias.evidence_id},
                {"parent_evidence_id": other_family.evidence_id},
                {
                    "source_id": other_source.source_id,
                    "source_version_id": other_source.source_version_id,
                },
            )
        ):
            with self.subTest(changes=changes):
                revision = replace(
                    make_revision(original, f"synthetic-bad-parent-{index}"), **changes
                )
                with self.assertRaises(ReferentialIntegrityError):
                    self.service.ingest(revision)
                self.assertIsNone(
                    self.repo.get_ingestion_envelope(revision.evidence_id)
                )
        self.assertEqual(len(self.repo.list_evidence()), 2)

    def test_parent_retrieval_and_availability_cannot_follow_child(self) -> None:
        original = make_envelope(self.source)
        self.service.ingest(original)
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
                revision = replace(
                    make_revision(original),
                    last_updated_at=original.last_updated_at,
                    **changes,
                )
                with self.assertRaises(PointInTimeIntegrityError):
                    self.service.ingest(revision)
        equal = replace(
            make_revision(original),
            last_updated_at=original.last_updated_at,
            retrieved_at=original.retrieved_at,
            available_to_model_at=original.available_to_model_at,
        )
        self.assertTrue(self.service.ingest(equal).inserted)

    def test_legacy_evidence_and_families_cannot_acquire_ingestion_provenance(
        self,
    ) -> None:
        original = make_envelope(self.source)
        legacy = evidence_from(original, self.source)
        self.repo.append_evidence(legacy)
        revision = make_revision(original)
        for envelope in (
            original,
            replace(original, evidence_id="synthetic-legacy-alias"),
            revision,
            replace(revision, parent_evidence_id=None, lineage_relation=None),
        ):
            with self.subTest(evidence_id=envelope.evidence_id):
                with self.assertRaises(ImmutableRecordConflict):
                    self.service.ingest(envelope)
                self.assertIsNone(
                    self.repo.get_ingestion_envelope(envelope.evidence_id)
                )
        self.assertEqual(self.repo.list_evidence(), (legacy,))

    def test_envelope_queries_filter_aliases_by_evidence_availability(self) -> None:
        envelope = make_envelope(self.source)
        alias = replace(envelope, evidence_id="synthetic-query-alias")
        self.service.ingest(envelope)
        self.service.ingest(alias)
        for submitted in (envelope, alias):
            for cutoff in (
                submitted.first_published_at,
                submitted.retrieved_at,
                submitted.available_to_model_at - timedelta(microseconds=1),
            ):
                with self.subTest(evidence_id=submitted.evidence_id, cutoff=cutoff):
                    self.assertIsNone(
                        self.repo.get_ingestion_envelope(
                            submitted.evidence_id, as_of=cutoff
                        )
                    )
            for cutoff in (None, submitted.available_to_model_at):
                self.assertEqual(
                    self.repo.get_ingestion_envelope(
                        submitted.evidence_id, as_of=cutoff
                    ),
                    submitted,
                )

    def test_envelope_queries_validate_ids_and_cutoffs_even_when_missing(self) -> None:
        envelope = make_envelope(self.source)
        self.service.ingest(envelope)
        self.assertIsNone(self.repo.get_ingestion_envelope("missing-id"))
        for identifier in ("", " \t\n", None, 123):
            with self.subTest(identifier=identifier):
                with self.assertRaises(ValueError):
                    self.repo.get_ingestion_envelope(identifier)
        for identifier in (envelope.evidence_id, "missing-id"):
            for cutoff in (timestamp(3).replace(tzinfo=None), "2026-01-03", 123):
                with self.subTest(identifier=identifier, cutoff=cutoff):
                    with self.assertRaises(ValueError):
                        self.repo.get_ingestion_envelope(identifier, as_of=cutoff)

    def test_repeated_hour_uses_actual_instants_for_policy_and_query_cutoffs(
        self,
    ) -> None:
        zone = ZoneInfo("America/New_York")
        first_pass = datetime(2026, 11, 1, 1, 45, tzinfo=zone, fold=0)
        second_pass = datetime(2026, 11, 1, 1, 15, tzinfo=zone, fold=1)
        source = replace(
            make_source("synthetic-dst"),
            retrieved_at=first_pass,
            available_to_model_at=first_pass,
            active_until=None,
        )
        self.repo.append_source_definition(source)
        envelope = replace(
            make_envelope(source),
            first_published_at=first_pass,
            last_updated_at=None,
            retrieved_at=first_pass,
            available_to_model_at=second_pass,
        )
        self.service.ingest(envelope)
        self.assertIsNone(
            self.repo.get_ingestion_envelope(envelope.evidence_id, as_of=first_pass)
        )
        self.assertEqual(
            self.repo.get_ingestion_envelope(envelope.evidence_id, as_of=second_pass),
            envelope,
        )
        newer = replace(
            source,
            source_version_id="synthetic-dst-revoked",
            supersedes_source_version_id=source.source_version_id,
            available_to_model_at=datetime(2026, 11, 1, 1, 0, tzinfo=zone, fold=1),
            enabled=False,
        )
        self.repo.append_source_definition(newer)
        self.assert_policy_rejected(
            replace(envelope, evidence_id="synthetic-dst-new-attempt")
        )

    def test_append_acquires_writer_lock_before_identity_or_policy_queries(
        self,
    ) -> None:
        statements: list[str] = []
        self.repo._connection.set_trace_callback(statements.append)
        try:
            self.service.ingest(make_envelope(self.source))
        finally:
            self.repo._connection.set_trace_callback(None)
        self.assertEqual(statements[0].strip().upper(), "BEGIN IMMEDIATE")
        self.assertEqual(statements[-1].strip().upper(), "COMMIT")

    def test_lineage_or_receipt_failure_rolls_back_raw_content_and_provenance(
        self,
    ) -> None:
        original = make_envelope(self.source)
        self.service.ingest(original)
        for table in ("evidence_lineage", "ingestion_records"):
            with self.subTest(table=table):
                self.repo._connection.execute(
                    f"""
                    CREATE TEMP TRIGGER synthetic_ingestion_failure
                    AFTER INSERT ON {table}
                    BEGIN
                        SELECT RAISE(FAIL, 'synthetic ingestion failure');
                    END
                    """
                )
                revision = make_revision(original)
                with self.assertRaisesRegex(
                    sqlite3.IntegrityError, "synthetic ingestion"
                ):
                    self.service.ingest(revision)
                self.assertFalse(self.repo._connection.in_transaction)
                self.assertEqual(len(self.repo.list_evidence()), 1)
                self.assertIsNone(
                    self.repo.get_ingestion_envelope(revision.evidence_id)
                )
                self.assertEqual(
                    self.repo._connection.execute(
                        "SELECT * FROM evidence_lineage"
                    ).fetchall(),
                    [],
                )
                self.repo._connection.execute(
                    "DROP TRIGGER synthetic_ingestion_failure"
                )
        self.assertTrue(self.service.ingest(make_revision(original)).inserted)

    def test_nested_failed_append_preserves_callers_pending_work(self) -> None:
        original = make_envelope(self.source)
        self.service.ingest(original)
        connection = self.repo._connection
        connection.execute("CREATE TABLE synthetic_markers(value TEXT NOT NULL)")
        connection.execute(
            """
            CREATE TEMP TRIGGER synthetic_receipt_failure
            AFTER INSERT ON ingestion_records
            BEGIN
                INSERT INTO synthetic_markers(value) VALUES ('trigger-write');
                SELECT RAISE(FAIL, 'synthetic receipt failure');
            END
            """
        )
        connection.execute("BEGIN")
        connection.execute(
            "INSERT INTO synthetic_markers(value) VALUES ('caller-write')"
        )
        with self.assertRaisesRegex(
            sqlite3.IntegrityError, "synthetic receipt failure"
        ):
            self.service.ingest(make_revision(original))
        self.assertTrue(connection.in_transaction)
        self.assertEqual(
            [
                row[0]
                for row in connection.execute("SELECT value FROM synthetic_markers")
            ],
            ["caller-write"],
        )
        self.assertEqual(len(self.repo.list_evidence()), 1)
        connection.commit()
        with closing(sqlite3.connect(self.db_path)) as observer:
            self.assertEqual(
                observer.execute("SELECT value FROM synthetic_markers").fetchall(),
                [("caller-write",)],
            )
            self.assertEqual(
                observer.execute(
                    "SELECT COUNT(*) FROM ingestion_records"
                ).fetchone()[0],
                1,
            )

    def test_nested_success_does_not_commit_the_callers_transaction(self) -> None:
        envelope = make_envelope(self.source)
        connection = self.repo._connection
        connection.execute("CREATE TABLE synthetic_markers(value TEXT NOT NULL)")
        connection.execute("BEGIN")
        connection.execute(
            "INSERT INTO synthetic_markers(value) VALUES ('caller-write')"
        )
        self.assertTrue(self.service.ingest(envelope).inserted)
        self.assertFalse(self.service.ingest(envelope).inserted)
        self.assertTrue(connection.in_transaction)
        with closing(sqlite3.connect(self.db_path)) as observer:
            for table in ("synthetic_markers", "evidence_records", "ingestion_records"):
                self.assertEqual(
                    observer.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0
                )
        connection.rollback()
        self.assertIsNone(self.repo.get_evidence(envelope.evidence_id))
        self.assertIsNone(self.repo.get_ingestion_envelope(envelope.evidence_id))

    def test_concurrent_exact_and_alias_retries_have_one_canonical_record(self) -> None:
        for index, use_alias in enumerate((False, True)):
            with self.subTest(use_alias=use_alias):
                original = replace(
                    make_envelope(self.source, f"synthetic-thread-{index}"),
                    document_family_id=f"synthetic-ir:thread-family-{index}",
                )
                second = (
                    replace(original, evidence_id="synthetic-thread-alias")
                    if use_alias else original
                )
                ready = Barrier(2)

                def ingest(envelope: IngestionEnvelope) -> AppendResult:
                    with SQLiteResearchRepository(self.db_path) as repo:
                        ready.wait(timeout=10)
                        return IngestionService(repo).ingest(envelope)

                with ThreadPoolExecutor(max_workers=2) as workers:
                    futures = [
                        workers.submit(ingest, envelope)
                        for envelope in (original, second)
                    ]
                    results = [future.result(timeout=15) for future in futures]
                self.assertEqual(
                    sorted(result.inserted for result in results), [False, True]
                )
                self.assertEqual(results[0].record_id, results[1].record_id)
                self.assertEqual(
                    len(
                        self.repo.list_evidence(
                            document_family_id=original.document_family_id
                        )
                    ),
                    1,
                )
                for submitted in (original, second):
                    self.assertEqual(
                        self.repo.get_ingestion_envelope(submitted.evidence_id),
                        submitted,
                    )


if __name__ == "__main__":
    unittest.main()
