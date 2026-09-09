from __future__ import annotations

from dataclasses import FrozenInstanceError, replace
from datetime import date, datetime, timedelta, timezone
import json
import unittest
from zoneinfo import ZoneInfo

from causal_investment_engine import (
    EvidenceStatus,
    IngestionEnvelope,
    LicenseClass,
    LineageRelation,
    SourceDefinition,
    SourceTier,
    SourceType,
    SourceUse,
)
from causal_investment_engine.repository.serialization import (
    canonical_record_json,
    immutable_record_hash,
)


def timestamp(hour: int = 12) -> datetime:
    return datetime(2026, 1, 2, hour, tzinfo=timezone.utc)


def repeated_hour(minute: int, fold: int) -> datetime:
    return datetime(
        2026, 11, 1, 1, minute, tzinfo=ZoneInfo("America/New_York"), fold=fold
    )


def make_source() -> SourceDefinition:
    return SourceDefinition(
        source_id="synthetic-ir",
        source_version_id="synthetic-ir-policy-v1",
        source_name="Synthetic Semiconductor IR",
        source_tier=SourceTier.PRIMARY,
        source_type=SourceType.COMPANY_IR,
        is_primary=True,
        license_class=LicenseClass.SYNTHETIC,
        allowed_uses=(SourceUse.RAW_STORAGE, SourceUse.INTERNAL_RESEARCH),
        license_reference="synthetic-fixture-policy-v1",
        redistribution_constraints="Internal synthetic fixture only",
        cadence="event-driven",
        active_from=timestamp(8),
        retrieved_at=timestamp(9),
        available_to_model_at=timestamp(10),
        enabled=True,
        canonical_domain="semiconductor.example.test",
        provider="synthetic-adapter",
        active_until=timestamp(20),
    )


def make_envelope() -> IngestionEnvelope:
    return IngestionEnvelope(
        evidence_id="synthetic-evidence-v1",
        source_id="synthetic-ir",
        source_version_id="synthetic-ir-policy-v1",
        document_family_id="synthetic-release-1",
        evidence_status=EvidenceStatus.CONFIRMED,
        title="Synthetic capacity announcement",
        raw_content="Synthetic capacity is unchanged.\n",
        first_published_at=timestamp(11),
        last_updated_at=timestamp(12),
        retrieved_at=timestamp(13),
        available_to_model_at=timestamp(14),
        adapter_name="synthetic-ir-adapter",
        adapter_version="fixture-v1",
        requested_uses=(SourceUse.RAW_STORAGE, SourceUse.INTERNAL_RESEARCH),
        canonical_url="https://semiconductor.example.test/release-1",
        provider_record_id="synthetic-provider-record-1",
        language="en",
        metadata_json='{"fixture": true, "provenance": {"batch": "synthetic-1"}}',
    )


class SourceDefinitionContractTests(unittest.TestCase):
    def test_retains_source_policy_and_provenance(self) -> None:
        source = make_source()
        payload = json.loads(canonical_record_json(source))
        self.assertEqual(payload["source_id"], "synthetic-ir")
        self.assertEqual(payload["source_version_id"], "synthetic-ir-policy-v1")
        self.assertEqual(payload["source_name"], "Synthetic Semiconductor IR")
        self.assertEqual(payload["source_tier"], "primary")
        self.assertEqual(payload["source_type"], "company_ir")
        self.assertIs(payload["is_primary"], True)
        self.assertEqual(payload["license_class"], "synthetic")
        self.assertEqual(payload["license_reference"], "synthetic-fixture-policy-v1")
        self.assertEqual(
            payload["redistribution_constraints"], "Internal synthetic fixture only"
        )
        self.assertEqual(payload["cadence"], "event-driven")
        self.assertEqual(payload["canonical_domain"], "semiconductor.example.test")
        self.assertEqual(payload["provider"], "synthetic-adapter")
        self.assertIs(payload["enabled"], True)
        self.assertEqual(source.active_from, timestamp(8))
        self.assertEqual(source.retrieved_at, timestamp(9))
        self.assertEqual(source.available_to_model_at, timestamp(10))
        self.assertEqual(source.active_until, timestamp(20))
        self.assertIsNone(source.supersedes_source_version_id)

    def test_required_policy_text_rejects_missing_blank_and_wrong_types(self) -> None:
        source = make_source()
        for name in (
            "source_id", "source_version_id", "source_name", "license_reference",
            "redistribution_constraints", "cadence",
        ):
            for value in (None, "", " \t\n", 123):
                with self.subTest(field=name, value=value):
                    with self.assertRaisesRegex(ValueError, name):
                        replace(source, **{name: value})

    def test_classifications_require_enum_instances(self) -> None:
        source = make_source()
        for name in ("source_tier", "source_type", "license_class"):
            for value in (getattr(source, name).value, None, EvidenceStatus.CONFIRMED):
                with self.subTest(field=name, value=value):
                    with self.assertRaisesRegex(ValueError, name):
                        replace(source, **{name: value})

    def test_flags_require_actual_booleans(self) -> None:
        source = make_source()
        for name in ("is_primary", "enabled"):
            for value in (0, 1, "true", "false", None):
                with self.subTest(field=name, value=value):
                    with self.assertRaisesRegex(ValueError, name):
                        replace(source, **{name: value})
        self.assertIs(replace(source, enabled=False).enabled, False)

    def test_primary_designation_matches_source_tier(self) -> None:
        source = make_source()
        for tier in SourceTier:
            is_primary = tier is SourceTier.PRIMARY
            with self.subTest(tier=tier):
                valid = replace(source, source_tier=tier, is_primary=is_primary)
                self.assertIs(valid.is_primary, is_primary)
                with self.assertRaisesRegex(ValueError, "is_primary"):
                    replace(source, source_tier=tier, is_primary=not is_primary)

    def test_source_requires_domain_or_provider(self) -> None:
        source = make_source()
        with self.assertRaisesRegex(ValueError, "canonical_domain or provider"):
            replace(source, canonical_domain=None, provider=None)
        self.assertIsNone(replace(source, canonical_domain=None).canonical_domain)
        self.assertIsNone(replace(source, provider=None).provider)

    def test_supplied_source_locators_must_be_nonempty_text(self) -> None:
        source = make_source()
        for name in ("canonical_domain", "provider"):
            for value in ("", " \t\n", 123):
                with self.subTest(field=name, value=value):
                    with self.assertRaisesRegex(ValueError, name):
                        replace(source, **{name: value})

    def test_license_class_never_implies_permission(self) -> None:
        for license_class in LicenseClass:
            with self.subTest(license_class=license_class):
                source = replace(make_source(), license_class=license_class, allowed_uses=())
                self.assertEqual(source.allowed_uses, ())
                declared = replace(source, allowed_uses=(SourceUse.INTERNAL_RESEARCH,))
                self.assertEqual(declared.allowed_uses, (SourceUse.INTERNAL_RESEARCH,))
                self.assertNotIn(SourceUse.RAW_STORAGE, declared.allowed_uses)
                self.assertNotIn(SourceUse.REDISTRIBUTION, declared.allowed_uses)

    def test_policy_timestamps_require_aware_datetimes(self) -> None:
        source = make_source()
        for name in ("active_from", "active_until", "retrieved_at", "available_to_model_at"):
            for value in (timestamp().replace(tzinfo=None), "2026-01-02T12:00:00Z", date(2026, 1, 2), 0, True):
                with self.subTest(field=name, value=value):
                    with self.assertRaisesRegex(ValueError, name):
                        replace(source, **{name: value})
        for name in ("active_from", "retrieved_at", "available_to_model_at"):
            with self.subTest(field=name, value=None):
                with self.assertRaisesRegex(ValueError, name):
                    replace(source, **{name: None})
        self.assertIsNone(replace(source, active_until=None).active_until)

    def test_policy_availability_cannot_precede_retrieval(self) -> None:
        source = make_source()
        with self.assertRaisesRegex(ValueError, "available_to_model_at"):
            replace(source, available_to_model_at=source.retrieved_at - timedelta(microseconds=1))
        simultaneous = replace(source, available_to_model_at=source.retrieved_at)
        self.assertEqual(simultaneous.available_to_model_at, simultaneous.retrieved_at)

    def test_effective_window_must_have_positive_duration(self) -> None:
        source = make_source()
        for end in (source.active_from, source.active_from - timedelta(microseconds=1)):
            with self.subTest(active_until=end):
                with self.assertRaisesRegex(ValueError, "active_until"):
                    replace(source, active_until=end)
        self.assertEqual(
            replace(source, active_until=source.active_from + timedelta(microseconds=1)).active_until,
            source.active_from + timedelta(microseconds=1),
        )

    def test_effective_dates_are_independent_of_policy_knowledge(self) -> None:
        source = make_source()
        backdated = replace(source, active_from=timestamp(1), active_until=timestamp(2))
        self.assertLess(backdated.active_until, backdated.retrieved_at)
        self.assertEqual(backdated.available_to_model_at, source.available_to_model_at)
        future_policy = replace(source, active_from=timestamp(18), active_until=None)
        self.assertGreater(future_policy.active_from, future_policy.available_to_model_at)

    def test_timezone_offsets_use_instant_comparisons(self) -> None:
        source = make_source()
        offset = timezone(timedelta(hours=-8))
        simultaneous = replace(source, available_to_model_at=source.retrieved_at.astimezone(offset))
        self.assertEqual(simultaneous.available_to_model_at, simultaneous.retrieved_at)
        with self.assertRaisesRegex(ValueError, "active_until"):
            replace(source, active_until=source.active_from.astimezone(offset))
        with self.assertRaisesRegex(ValueError, "available_to_model_at"):
            replace(source, available_to_model_at=(source.retrieved_at - timedelta(microseconds=1)).astimezone(offset))

    def test_repeated_hour_cannot_backdate_policy_availability(self) -> None:
        # 01:45 EDT precedes 01:15 EST despite its later clock display.
        with self.assertRaisesRegex(ValueError, "available_to_model_at"):
            replace(
                make_source(),
                retrieved_at=repeated_hour(15, fold=1),
                available_to_model_at=repeated_hour(45, fold=0),
            )

    def test_repeated_hour_effective_window_uses_elapsed_time(self) -> None:
        source = make_source()
        with self.assertRaisesRegex(ValueError, "active_until"):
            replace(
                source,
                active_from=repeated_hour(15, fold=1),
                active_until=repeated_hour(45, fold=0),
            )
        valid = replace(
            source,
            active_from=repeated_hour(45, fold=0),
            active_until=repeated_hour(15, fold=1),
            retrieved_at=repeated_hour(50, fold=0),
            available_to_model_at=repeated_hour(10, fold=1),
        )
        self.assertEqual(valid.active_until - valid.active_from, timedelta(minutes=30))
        self.assertEqual(valid.available_to_model_at - valid.retrieved_at, timedelta(minutes=20))
        for name in ("active_from", "active_until", "retrieved_at", "available_to_model_at"):
            self.assertIs(getattr(valid, name).tzinfo, timezone.utc)

    def test_supersession_reference_rejects_self_blank_and_wrong_type(self) -> None:
        source = make_source()
        for parent in (source.source_version_id, "", " \t\n", 123):
            with self.subTest(parent=parent):
                with self.assertRaisesRegex(ValueError, "supersedes_source_version_id"):
                    replace(source, supersedes_source_version_id=parent)

    def test_policy_revision_retains_immutable_original(self) -> None:
        source = make_source()
        original_hash = immutable_record_hash(source)
        revised = replace(
            source,
            source_version_id="synthetic-ir-policy-v2",
            supersedes_source_version_id=source.source_version_id,
            enabled=False,
            allowed_uses=(),
            retrieved_at=timestamp(15),
            available_to_model_at=timestamp(16),
        )
        self.assertEqual(revised.source_id, source.source_id)
        self.assertEqual(revised.supersedes_source_version_id, source.source_version_id)
        self.assertEqual(source.source_version_id, "synthetic-ir-policy-v1")
        self.assertTrue(source.enabled)
        self.assertIn(SourceUse.RAW_STORAGE, source.allowed_uses)
        self.assertEqual(immutable_record_hash(source), original_hash)
        self.assertNotEqual(immutable_record_hash(revised), original_hash)


class IngestionEnvelopeContractTests(unittest.TestCase):
    def test_retains_content_timestamps_and_adapter_provenance(self) -> None:
        envelope = make_envelope()
        payload = json.loads(canonical_record_json(envelope))
        self.assertEqual(payload["evidence_id"], "synthetic-evidence-v1")
        self.assertEqual(payload["source_id"], "synthetic-ir")
        self.assertEqual(payload["source_version_id"], "synthetic-ir-policy-v1")
        self.assertEqual(payload["document_family_id"], "synthetic-release-1")
        self.assertEqual(payload["evidence_status"], "confirmed")
        self.assertEqual(payload["title"], "Synthetic capacity announcement")
        self.assertEqual(payload["raw_content"], "Synthetic capacity is unchanged.\n")
        self.assertEqual(payload["adapter_name"], "synthetic-ir-adapter")
        self.assertEqual(payload["adapter_version"], "fixture-v1")
        self.assertEqual(payload["canonical_url"], "https://semiconductor.example.test/release-1")
        self.assertEqual(payload["provider_record_id"], "synthetic-provider-record-1")
        self.assertEqual(payload["language"], "en")
        self.assertEqual(json.loads(envelope.metadata_json)["provenance"], {"batch": "synthetic-1"})
        self.assertEqual(envelope.first_published_at, timestamp(11))
        self.assertEqual(envelope.last_updated_at, timestamp(12))
        self.assertEqual(envelope.retrieved_at, timestamp(13))
        self.assertEqual(envelope.available_to_model_at, timestamp(14))
        self.assertIsNone(envelope.parent_evidence_id)
        self.assertIsNone(envelope.lineage_relation)

    def test_required_envelope_text_rejects_missing_blank_and_wrong_types(self) -> None:
        envelope = make_envelope()
        for name in (
            "evidence_id", "source_id", "source_version_id", "document_family_id",
            "title", "raw_content", "adapter_name", "adapter_version", "language",
            "metadata_json",
        ):
            for value in (None, "", " \t\n", 123):
                with self.subTest(field=name, value=value):
                    with self.assertRaisesRegex(ValueError, name):
                        replace(envelope, **{name: value})

    def test_document_requires_url_or_provider_record_id(self) -> None:
        envelope = make_envelope()
        with self.assertRaisesRegex(ValueError, "canonical_url or provider_record_id"):
            replace(envelope, canonical_url=None, provider_record_id=None)
        self.assertIsNone(replace(envelope, canonical_url=None).canonical_url)
        self.assertIsNone(replace(envelope, provider_record_id=None).provider_record_id)

    def test_supplied_document_locators_must_be_nonempty_text(self) -> None:
        envelope = make_envelope()
        for name in ("canonical_url", "provider_record_id"):
            for value in ("", " \t\n", 123):
                with self.subTest(field=name, value=value):
                    with self.assertRaisesRegex(ValueError, name):
                        replace(envelope, **{name: value})

    def test_raw_content_requires_valid_utf8_text(self) -> None:
        envelope = make_envelope()
        for content in (b"valid UTF-8 bytes", b"\xff", "unpaired \ud800 surrogate", "unpaired \udfff surrogate"):
            with self.subTest(content=repr(content)):
                with self.assertRaisesRegex(ValueError, "raw_content"):
                    replace(envelope, raw_content=content)

    def test_raw_content_preserves_unicode_whitespace_and_line_endings(self) -> None:
        content = "  Synthetic 半導体 café e\u0301 🧪\r\nSecond line\n\t "
        envelope = replace(make_envelope(), raw_content=content)
        self.assertEqual(envelope.raw_content.encode("utf-8"), content.encode("utf-8"))
        self.assertEqual(json.loads(canonical_record_json(envelope))["raw_content"], content)
        self.assertNotEqual(
            immutable_record_hash(envelope),
            immutable_record_hash(replace(envelope, raw_content=content.replace("\r\n", "\n"))),
        )

    def test_requested_uses_must_explicitly_include_raw_storage(self) -> None:
        envelope = make_envelope()
        for uses in ((), (SourceUse.INTERNAL_RESEARCH,), (SourceUse.REDISTRIBUTION,)):
            with self.subTest(uses=uses):
                with self.assertRaisesRegex(ValueError, "raw_storage"):
                    replace(envelope, requested_uses=uses)
        self.assertEqual(
            replace(envelope, requested_uses=(SourceUse.RAW_STORAGE,)).requested_uses,
            (SourceUse.RAW_STORAGE,),
        )

    def test_evidence_classifications_require_enum_instances(self) -> None:
        envelope = make_envelope()
        for value in ("confirmed", None, SourceTier.PRIMARY):
            with self.subTest(evidence_status=value):
                with self.assertRaisesRegex(ValueError, "evidence_status"):
                    replace(envelope, evidence_status=value)
        for value in ("correction", SourceUse.RAW_STORAGE, 123):
            with self.subTest(lineage_relation=value):
                with self.assertRaisesRegex(ValueError, "lineage_relation"):
                    replace(envelope, parent_evidence_id="synthetic-parent", lineage_relation=value)

    def test_source_timestamps_require_aware_datetimes(self) -> None:
        envelope = make_envelope()
        for name in ("first_published_at", "last_updated_at", "retrieved_at", "available_to_model_at"):
            for value in (timestamp().replace(tzinfo=None), "2026-01-02T12:00:00Z", date(2026, 1, 2), 0, True):
                with self.subTest(field=name, value=value):
                    with self.assertRaisesRegex(ValueError, name):
                        replace(envelope, **{name: value})
        for name in ("first_published_at", "retrieved_at", "available_to_model_at"):
            with self.subTest(field=name, value=None):
                with self.assertRaisesRegex(ValueError, name):
                    replace(envelope, **{name: None})
        self.assertIsNone(replace(envelope, last_updated_at=None).last_updated_at)

    def test_rejects_publication_after_retrieval(self) -> None:
        envelope = make_envelope()
        with self.assertRaisesRegex(ValueError, "retrieved_at"):
            replace(envelope, first_published_at=envelope.retrieved_at + timedelta(microseconds=1))

    def test_rejects_availability_before_retrieval(self) -> None:
        envelope = make_envelope()
        with self.assertRaisesRegex(ValueError, "available_to_model_at"):
            replace(envelope, available_to_model_at=envelope.retrieved_at - timedelta(microseconds=1))

    def test_update_must_be_within_publication_and_retrieval(self) -> None:
        envelope = make_envelope()
        for updated in (
            envelope.first_published_at - timedelta(microseconds=1),
            envelope.retrieved_at + timedelta(microseconds=1),
        ):
            with self.subTest(last_updated_at=updated):
                with self.assertRaisesRegex(ValueError, "last_updated_at"):
                    replace(envelope, last_updated_at=updated)
        for updated in (envelope.first_published_at, envelope.retrieved_at):
            with self.subTest(last_updated_at=updated):
                self.assertEqual(replace(envelope, last_updated_at=updated).last_updated_at, updated)

    def test_equal_timestamps_and_equivalent_offsets_are_valid(self) -> None:
        instant = timestamp()
        offset_instant = instant.astimezone(timezone(timedelta(hours=5, minutes=30)))
        envelope = replace(
            make_envelope(),
            first_published_at=instant,
            last_updated_at=offset_instant,
            retrieved_at=instant,
            available_to_model_at=offset_instant,
        )
        self.assertEqual(envelope.first_published_at, envelope.available_to_model_at)
        utc = replace(envelope, last_updated_at=instant, available_to_model_at=instant)
        self.assertEqual(immutable_record_hash(envelope), immutable_record_hash(utc))
        with self.assertRaisesRegex(ValueError, "available_to_model_at"):
            replace(envelope, available_to_model_at=offset_instant - timedelta(microseconds=1))

    def test_repeated_hour_cannot_hide_invalid_source_timestamp_order(self) -> None:
        # Comparing datetimes that share ZoneInfo directly ignores fold; these
        # clock readings are increasing while their actual instants decrease.
        first_pass = repeated_hour(45, fold=0)
        second_pass = repeated_hour(15, fold=1)
        early = repeated_hour(0, fold=0) - timedelta(hours=1)
        late = repeated_hour(59, fold=1)
        cases = (
            (
                "retrieved_at",
                dict(first_published_at=second_pass, retrieved_at=first_pass),
            ),
            (
                "available_to_model_at",
                dict(retrieved_at=second_pass, available_to_model_at=first_pass),
            ),
            (
                "last_updated_at",
                dict(first_published_at=second_pass, last_updated_at=first_pass),
            ),
            (
                "last_updated_at",
                dict(last_updated_at=second_pass, retrieved_at=first_pass),
            ),
        )
        base = replace(
            make_envelope(),
            first_published_at=early,
            last_updated_at=None,
            retrieved_at=late,
            available_to_model_at=late,
        )
        for expected_field, changes in cases:
            with self.subTest(changes=changes):
                with self.assertRaisesRegex(ValueError, expected_field):
                    replace(base, **changes)

    def test_valid_source_version_can_cross_repeated_hour(self) -> None:
        envelope = replace(
            make_envelope(),
            first_published_at=repeated_hour(40, fold=0),
            last_updated_at=repeated_hour(50, fold=0),
            retrieved_at=repeated_hour(10, fold=1),
            available_to_model_at=repeated_hour(20, fold=1),
        )
        self.assertEqual(envelope.retrieved_at - envelope.first_published_at, timedelta(minutes=30))
        self.assertEqual(envelope.retrieved_at - envelope.last_updated_at, timedelta(minutes=20))
        self.assertEqual(envelope.available_to_model_at - envelope.retrieved_at, timedelta(minutes=10))
        for name in ("first_published_at", "last_updated_at", "retrieved_at", "available_to_model_at"):
            self.assertIs(getattr(envelope, name).tzinfo, timezone.utc)

    def test_metadata_must_encode_json_object(self) -> None:
        envelope = make_envelope()
        for metadata in ('{"truncated":', "not JSON", "[]", "null", '"text"', "1", "true"):
            with self.subTest(metadata=metadata):
                with self.assertRaisesRegex(ValueError, "metadata_json"):
                    replace(envelope, metadata_json=metadata)
        for metadata in ("{}", '{ "nested": {"items": [1, true, null]}, "unicode": "半導体" }'):
            with self.subTest(metadata=metadata):
                self.assertEqual(replace(envelope, metadata_json=metadata).metadata_json, metadata)

    def test_metadata_rejects_nonstandard_numeric_constants(self) -> None:
        envelope = make_envelope()
        for constant in ("NaN", "Infinity", "-Infinity"):
            for metadata in (
                '{"value": ' + constant + '}',
                '{"nested": [{"value": ' + constant + '}]}'
            ):
                with self.subTest(metadata=metadata):
                    with self.assertRaisesRegex(ValueError, "metadata_json"):
                        replace(envelope, metadata_json=metadata)
            quoted = json.dumps({"value": constant})
            self.assertEqual(replace(envelope, metadata_json=quoted).metadata_json, quoted)

    def test_lineage_requires_parent_and_relation_together(self) -> None:
        envelope = make_envelope()
        for changes in (
            {"parent_evidence_id": "synthetic-parent"},
            {"lineage_relation": LineageRelation.CORRECTION},
        ):
            with self.subTest(changes=changes):
                with self.assertRaisesRegex(ValueError, "parent_evidence_id"):
                    replace(envelope, **changes)

    def test_lineage_rejects_self_blank_and_wrong_type_parent(self) -> None:
        envelope = make_envelope()
        for parent in (envelope.evidence_id, "", " \t\n", 123):
            with self.subTest(parent=parent):
                with self.assertRaisesRegex(ValueError, "parent_evidence_id"):
                    replace(envelope, parent_evidence_id=parent, lineage_relation=LineageRelation.CORRECTION)

    def test_denied_evidence_requires_denial_lineage(self) -> None:
        envelope = make_envelope()
        for parent, relation in ((None, None), ("synthetic-parent", LineageRelation.CORRECTION)):
            with self.subTest(parent=parent, relation=relation):
                with self.assertRaisesRegex(ValueError, "denied evidence"):
                    replace(envelope, evidence_status=EvidenceStatus.DENIED, parent_evidence_id=parent, lineage_relation=relation)
        denial = replace(
            envelope,
            evidence_status=EvidenceStatus.DENIED,
            parent_evidence_id="synthetic-parent",
            lineage_relation=LineageRelation.DENIAL,
        )
        self.assertIs(denial.lineage_relation, LineageRelation.DENIAL)

    def test_denial_relation_requires_denied_status(self) -> None:
        envelope = make_envelope()
        for status in EvidenceStatus:
            if status is EvidenceStatus.DENIED:
                continue
            with self.subTest(status=status):
                with self.assertRaisesRegex(ValueError, "denial lineage"):
                    replace(envelope, evidence_status=status, parent_evidence_id="synthetic-parent", lineage_relation=LineageRelation.DENIAL)

    def test_content_revision_retains_immutable_original(self) -> None:
        envelope = make_envelope()
        original_hash = immutable_record_hash(envelope)
        revision = replace(
            envelope,
            evidence_id="synthetic-evidence-v2",
            raw_content="Synthetic correction: capacity has increased.\n",
            parent_evidence_id=envelope.evidence_id,
            lineage_relation=LineageRelation.CORRECTION,
            last_updated_at=timestamp(15),
            retrieved_at=timestamp(16),
            available_to_model_at=timestamp(17),
        )
        self.assertEqual(revision.parent_evidence_id, envelope.evidence_id)
        self.assertEqual(revision.document_family_id, envelope.document_family_id)
        self.assertEqual(revision.first_published_at, envelope.first_published_at)
        self.assertEqual(envelope.raw_content, "Synthetic capacity is unchanged.\n")
        self.assertIsNone(envelope.parent_evidence_id)
        self.assertEqual(envelope.last_updated_at, timestamp(12))
        self.assertEqual(immutable_record_hash(envelope), original_hash)
        self.assertNotEqual(immutable_record_hash(revision), original_hash)


class IngestionContractImmutabilityTests(unittest.TestCase):
    def test_records_reject_field_assignment_and_deletion(self) -> None:
        for record, field, value in (
            (make_source(), "source_name", "Changed name"),
            (make_source(), "allowed_uses", ()),
            (make_envelope(), "raw_content", "Changed content"),
            (make_envelope(), "requested_uses", ()),
        ):
            with self.subTest(record=type(record).__name__, field=field):
                with self.assertRaises(FrozenInstanceError):
                    setattr(record, field, value)
                with self.assertRaises(FrozenInstanceError):
                    delattr(record, field)

    def test_permission_collections_require_tuples_of_enum_instances(self) -> None:
        for record, field in (
            (make_source(), "allowed_uses"),
            (make_envelope(), "requested_uses"),
        ):
            for values in (
                [SourceUse.RAW_STORAGE],
                {SourceUse.RAW_STORAGE},
                frozenset((SourceUse.RAW_STORAGE,)),
                SourceUse.RAW_STORAGE,
                None,
                ("raw_storage",),
                (SourceUse.RAW_STORAGE, "internal_research"),
                (SourceUse.RAW_STORAGE, EvidenceStatus.CONFIRMED),
                (SourceUse.RAW_STORAGE, None),
            ):
                with self.subTest(record=type(record).__name__, values=values):
                    with self.assertRaisesRegex(ValueError, field):
                        replace(record, **{field: values})

    def test_duplicate_permissions_are_rejected(self) -> None:
        for record, field in (
            (make_source(), "allowed_uses"),
            (make_envelope(), "requested_uses"),
        ):
            with self.subTest(record=type(record).__name__):
                with self.assertRaisesRegex(ValueError, "unique"):
                    replace(record, **{field: (SourceUse.RAW_STORAGE, SourceUse.RAW_STORAGE)})

    def test_permission_order_has_one_canonical_record_hash(self) -> None:
        uses = tuple(SourceUse)
        expected = tuple(sorted(uses, key=lambda value: value.value))
        for record, field in (
            (make_source(), "allowed_uses"),
            (make_envelope(), "requested_uses"),
        ):
            with self.subTest(record=type(record).__name__):
                forward = replace(record, **{field: uses})
                reverse = replace(record, **{field: tuple(reversed(uses))})
                self.assertEqual(getattr(forward, field), expected)
                self.assertEqual(getattr(reverse, field), expected)
                self.assertEqual(immutable_record_hash(forward), immutable_record_hash(reverse))
                self.assertEqual(canonical_record_json(forward), canonical_record_json(reverse))


if __name__ == "__main__":
    unittest.main()
