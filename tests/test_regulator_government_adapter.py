from __future__ import annotations

from copy import deepcopy
from dataclasses import FrozenInstanceError, replace
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
from types import MappingProxyType
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

from causal_investment_engine import (
    RegulatorGovernmentAdapter,
    EvidenceRecord,
    EvidenceStatus,
    IngestionAdapter,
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
from causal_investment_engine.regulator_government import RegulatorGovernmentAdapter as ModuleAdapter
from causal_investment_engine.repository import (
    ImmutableRecordConflict,
    PointInTimeIntegrityError,
    ReferentialIntegrityError,
    SQLiteResearchRepository,
)
from causal_investment_engine.repository.serialization import immutable_record_hash
from factories import make_event


RAW_CONTENT = "  Synthetic 半導体 café e\u0301 🧪\r\nSecond line\n\t "
DOCUMENT_ID = "capacity-2026-01"


def timestamp(day: int, hour: int = 12) -> datetime:
    return datetime(2026, 1, day, hour, tzinfo=timezone.utc)


def make_metadata() -> dict[str, object]:
    return {
        "source_id": "synthetic-regulator",
        "source_version_id": "synthetic-regulator-policy-v1",
        "authority_id": "synthetic-authority",
        "jurisdiction": "synthetic-jurisdiction",
        "document_id": DOCUMENT_ID,
        "document_type": "export-rule",
        "canonical_url": "https://regulator.example.test/releases/capacity-2026-01",
        "title": "Synthetic semiconductor export-rule notice",
        "evidence_status": EvidenceStatus.REPORTED,
        "first_published_at": timestamp(2, 9),
        "retrieved_at": timestamp(2, 11),
        "available_to_model_at": timestamp(2),
        "requested_uses": ["raw_storage", SourceUse.INTERNAL_RESEARCH],
    }


def correction_metadata(parent: IngestionEnvelope) -> dict[str, object]:
    return {
        **make_metadata(),
        "document_id": "capacity-2026-01-correction",
        "root_document_id": DOCUMENT_ID,
        "canonical_url": "https://regulator.example.test/releases/capacity-correction",
        "title": "Synthetic capacity correction",
        "first_published_at": timestamp(3, 8),
        "retrieved_at": timestamp(3, 10),
        "available_to_model_at": timestamp(3, 11),
        "parent_evidence_id": parent.evidence_id,
        "lineage_relation": LineageRelation.CORRECTION,
    }


def make_source(
    source_id: str = "synthetic-regulator",
    source_type: SourceType = SourceType.REGULATOR,
) -> SourceDefinition:
    return SourceDefinition(
        source_id=source_id,
        source_version_id=f"{source_id}-policy-v1",
        source_name="Synthetic Regulator Documents",
        source_tier=SourceTier.PRIMARY,
        source_type=source_type,
        is_primary=True,
        license_class=LicenseClass.SYNTHETIC,
        allowed_uses=(SourceUse.RAW_STORAGE, SourceUse.INTERNAL_RESEARCH),
        license_reference="synthetic-regulator-government-policy",
        redistribution_constraints="Synthetic fixtures; redistribution prohibited",
        cadence="event-driven",
        canonical_domain="regulator.example.test",
        active_from=timestamp(1, 0),
        retrieved_at=timestamp(1, 8),
        available_to_model_at=timestamp(1, 9),
        enabled=True,
    )


class RegulatorGovernmentAdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.adapter = RegulatorGovernmentAdapter(source_type=SourceType.REGULATOR)

    def test_category_is_explicit_enum_only_and_adapter_is_immutable(self) -> None:
        with self.assertRaises(TypeError):
            RegulatorGovernmentAdapter()
        for category in (
            None, "regulator", "government", True, 1,
            SourceType.SEC_FILING, SourceType.COMPANY_IR, SourceType.NEWS_PROVIDER,
        ):
            with self.subTest(category=category):
                with self.assertRaises(ValueError):
                    RegulatorGovernmentAdapter(source_type=category)
        for category in (SourceType.REGULATOR, SourceType.GOVERNMENT):
            adapter = RegulatorGovernmentAdapter(source_type=category)
            self.assertIs(adapter.source_type, category)
            self.assertIsInstance(adapter, IngestionAdapter)
            envelope = adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
            generated = json.loads(envelope.metadata_json)["regulator_government"]
            self.assertEqual(generated["source_type"], category.value)
            with self.assertRaises(FrozenInstanceError):
                adapter.source_type = SourceType.GOVERNMENT

    def test_public_adapter_identity_and_default_metadata(self) -> None:
        self.assertIs(RegulatorGovernmentAdapter, ModuleAdapter)
        self.assertIsInstance(self.adapter, IngestionAdapter)
        self.assertIs(self.adapter.source_type, SourceType.REGULATOR)
        self.assertEqual(self.adapter.adapter_name, "regulator-government")
        self.assertEqual(self.adapter.adapter_version, "1")
        envelope = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        self.assertEqual(envelope.source_id, "synthetic-regulator")
        self.assertEqual(envelope.source_version_id, "synthetic-regulator-policy-v1")
        self.assertEqual(envelope.adapter_name, "regulator-government")
        self.assertEqual(envelope.adapter_version, "1")
        self.assertEqual(envelope.language, "en")
        self.assertIsNone(envelope.last_updated_at)
        self.assertIsNone(envelope.parent_evidence_id)
        self.assertIsNone(envelope.lineage_relation)
        self.assertIs(envelope.evidence_status, EvidenceStatus.REPORTED)
        self.assertEqual(
            envelope.document_family_id,
            "reggov:synthetic-regulator:synthetic-authority:synthetic-jurisdiction:capacity-2026-01",
        )
        self.assertEqual(envelope.evidence_id, f"{envelope.document_family_id}:v1")
        self.assertEqual(
            envelope.provider_record_id, "reggov:synthetic-authority:synthetic-jurisdiction:capacity-2026-01"
        )
        self.assertEqual(envelope.canonical_url, make_metadata()["canonical_url"])
        self.assertEqual(
            json.loads(envelope.metadata_json),
            {
                "regulator_government": {
                    "source_type": "regulator",
                    "jurisdiction": "synthetic-jurisdiction",
                    "document_type": "export-rule",
                    "effective_date": None,
                    "authority_id": "synthetic-authority",
                    "document_id": DOCUMENT_ID,
                    "root_document_id": DOCUMENT_ID,
                    "document_version": 1,
                },
                "provider_metadata_json": "{}",
            },
        )

    def test_equivalent_explicit_defaults_and_timezones_are_deterministic(self) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        offset = timezone(timedelta(hours=5, minutes=30))
        metadata = {
            **make_metadata(),
            "evidence_status": "reported",
            "requested_uses": ("internal_research", SourceUse.RAW_STORAGE),
            "first_published_at": timestamp(2, 9).astimezone(offset).isoformat(),
            "retrieved_at": "2026-01-02T11:00:00Z",
            "available_to_model_at": timestamp(2).astimezone(offset),
            "root_document_id": DOCUMENT_ID,
            "document_version": 1,
            "language": "en",
            "last_updated_at": None,
            "parent_evidence_id": None,
            "lineage_relation": None,
            "metadata_json": "{}",
            "effective_date": None,
        }
        normalized = self.adapter.to_envelope(
            RAW_CONTENT, metadata=dict(reversed(tuple(metadata.items())))
        )
        self.assertEqual(normalized, original)
        self.assertEqual(
            immutable_record_hash(normalized), immutable_record_hash(original)
        )

    def test_content_and_mapping_are_preserved_without_io_clock_or_hashing(self) -> None:
        metadata = make_metadata()
        metadata["metadata_json"] = '{ "unicode": "半導体", "nested": [1, true] }'
        before = deepcopy(metadata)
        with (
            patch("builtins.open", side_effect=AssertionError("filesystem")),
            patch("pathlib.Path.open", side_effect=AssertionError("filesystem")),
            patch("socket.create_connection", side_effect=AssertionError("network")),
            patch("urllib.request.urlopen", side_effect=AssertionError("network")),
            patch("time.time", side_effect=AssertionError("clock")),
            patch.object(EvidenceRecord, "sha256", side_effect=AssertionError("hash")),
        ):
            envelope = self.adapter.to_envelope(
                RAW_CONTENT, metadata=MappingProxyType(metadata)
            )
        self.assertEqual(metadata, before)
        self.assertEqual(envelope.raw_content.encode("utf-8"), RAW_CONTENT.encode("utf-8"))
        self.assertEqual(
            json.loads(envelope.metadata_json)["provider_metadata_json"],
            metadata["metadata_json"],
        )

    def test_opaque_identity_components_escape_delimiters_and_percent_literals(self) -> None:
        metadata = {
            **make_metadata(),
            "source_id": "synthetic regulator/a:b",
            "authority_id": " 半導体:A/B ",
            "jurisdiction": " EU/US:%2F ",
            "document_id": "release?x=1#part%2F",
        }
        envelope = self.adapter.to_envelope(RAW_CONTENT, metadata=metadata)
        source = "synthetic%20regulator%2Fa%3Ab"
        authority = "%20%E5%8D%8A%E5%B0%8E%E4%BD%93%3AA%2FB%20"
        jurisdiction = "%20EU%2FUS%3A%252F%20"
        release = "release%3Fx%3D1%23part%252F"
        self.assertEqual(envelope.document_family_id, f"reggov:{source}:{authority}:{jurisdiction}:{release}")
        self.assertEqual(envelope.evidence_id, f"reggov:{source}:{authority}:{jurisdiction}:{release}:v1")
        self.assertEqual(envelope.provider_record_id, f"reggov:{authority}:{jurisdiction}:{release}")
        declared = json.loads(envelope.metadata_json)["regulator_government"]
        self.assertEqual(declared["authority_id"], metadata["authority_id"])
        self.assertEqual(declared["jurisdiction"], metadata["jurisdiction"])
        self.assertEqual(declared["document_id"], metadata["document_id"])
        self.assertEqual(declared["root_document_id"], metadata["document_id"])
        for field, value in (
            ("source_id", source), ("authority_id", authority),
            ("jurisdiction", jurisdiction), ("document_id", release),
        ):
            with self.subTest(field=field):
                escaped_literal = self.adapter.to_envelope(
                    RAW_CONTENT, metadata={**metadata, field: value}
                )
                self.assertNotEqual(escaped_literal.evidence_id, envelope.evidence_id)
                self.assertEqual(escaped_literal.canonical_url, envelope.canonical_url)

    def test_opaque_identifiers_do_not_collapse_case_spaces_or_unicode_forms(self) -> None:
        for field in ("source_id", "authority_id", "jurisdiction", "document_id"):
            identities = set()
            for value in ("release", "Release", " release", "release ", "é", "e\u0301"):
                envelope = self.adapter.to_envelope(
                    RAW_CONTENT, metadata={**make_metadata(), field: value}
                )
                identities.add(envelope.evidence_id)
            with self.subTest(field=field):
                self.assertEqual(len(identities), 6)
        first = self.adapter.to_envelope(
            RAW_CONTENT, metadata={**make_metadata(), "authority_id": "a:b", "document_id": "c"}
        )
        second = self.adapter.to_envelope(
            RAW_CONTENT, metadata={**make_metadata(), "authority_id": "a", "document_id": "b:c"}
        )
        self.assertNotEqual(first.evidence_id, second.evidence_id)

    def test_document_identity_ignores_observation_metadata_and_locator(self) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        changed = self.adapter.to_envelope(
            "Synthetic changed release",
            metadata={
                **make_metadata(),
                "source_version_id": "synthetic-regulator-policy-v2",
                "title": "Changed title",
                "canonical_url": "https://archive.example.test/moved-release",
                "evidence_status": "confirmed",
                "retrieved_at": timestamp(4, 11),
                "available_to_model_at": timestamp(4),
                "effective_date": "2027-01-01",
                "document_type": "updated-declared-type",
            },
        )
        self.assertEqual(changed.evidence_id, original.evidence_id)
        self.assertEqual(changed.document_family_id, original.document_family_id)
        self.assertEqual(changed.provider_record_id, original.provider_record_id)

    def test_source_namespace_distinguishes_same_authority_jurisdiction_and_document(self) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        other = self.adapter.to_envelope(
            RAW_CONTENT, metadata={**make_metadata(), "source_id": "synthetic-other-regulator"}
        )
        self.assertNotEqual(other.evidence_id, original.evidence_id)
        self.assertNotEqual(other.document_family_id, original.document_family_id)
        self.assertEqual(other.provider_record_id, original.provider_record_id)

    def test_required_metadata_fields_cannot_be_omitted(self) -> None:
        for field in make_metadata():
            metadata = make_metadata()
            del metadata[field]
            with self.subTest(field=field):
                with self.assertRaisesRegex(ValueError, field):
                    self.adapter.to_envelope(RAW_CONTENT, metadata=metadata)

    def test_metadata_requires_mapping_and_rejects_unknown_override_fields(self) -> None:
        for value in (None, [], "{}", 1):
            with self.subTest(metadata=value):
                with self.assertRaises(ValueError):
                    self.adapter.to_envelope(RAW_CONTENT, metadata=value)
        for field in (
            "evidence_id", "document_family_id", "provider_record_id", "source_name",
            "source_tier", "source_type", "allowed_uses", "adapter_name",
            "adapter_version", "unexpected", 123,
        ):
            with self.subTest(field=field):
                with self.assertRaises(ValueError):
                    self.adapter.to_envelope(
                        RAW_CONTENT, metadata={**make_metadata(), field: "injected"}
                    )

    def test_declared_text_requires_nonblank_utf8_strings(self) -> None:
        for field in (
            "source_id", "source_version_id", "authority_id", "document_id",
            "root_document_id", "jurisdiction", "document_type", "title", "language",
        ):
            for value in (None, "", " \t\n", 123, True, "bad\ud800"):
                with self.subTest(field=field, value=repr(value)):
                    with self.assertRaisesRegex(ValueError, field):
                        self.adapter.to_envelope(
                            RAW_CONTENT, metadata={**make_metadata(), field: value}
                        )

    def test_absolute_http_urls_preserve_exact_caller_text(self) -> None:
        for url in (
            "http://regulator.example.test/release",
            "HTTPS://IR.EXAMPLE.TEST:443/a%2Fb?b=2&a=1#Details",
            "https://regulator.example.test/半導体?release=café",
            "https://regulator.example.test/a@b?redirect=user%40example.test",
            "https://[2001:db8::1]:8443/releases/1",
        ):
            with self.subTest(url=url):
                envelope = self.adapter.to_envelope(
                    RAW_CONTENT, metadata={**make_metadata(), "canonical_url": url}
                )
                self.assertEqual(envelope.canonical_url, url)

    def test_invalid_urls_credentials_whitespace_and_controls_are_rejected(self) -> None:
        values = (
            None, 123, "", " ", "/release", "//regulator.example.test/release",
            "ftp://regulator.example.test/release", "mailto:ir@example.test",
            "https:///release", "https://", "https://:443/release",
            "https://regulator.example.test:invalid/release",
            "https://regulator.example.test:65536/release", "https://[bad-address]/release",
            "https://user@regulator.example.test/release",
            "https://user:password@regulator.example.test/release",
            "https://@regulator.example.test/release",
            " https://regulator.example.test/release", "https://regulator.example.test/release ",
            "https://regulator.example.test/re lease", "https://regulator.example.test/re\nlease",
            "https://regulator.example.test/re\tlease", "https://regulator.example.test/re\x00lease",
            "https://regulator.example.test/re\x1flease", "https://regulator.example.test/re\x7flease",
            "https://regulator.example.test/re\x80lease", "https://regulator.example.test/re\u00a0lease",
            "https://regulator.example.test/\ud800",
        )
        for url in values:
            with self.subTest(url=repr(url)):
                with self.assertRaisesRegex(ValueError, "canonical_url"):
                    self.adapter.to_envelope(
                        RAW_CONTENT, metadata={**make_metadata(), "canonical_url": url}
                    )

    def test_requested_uses_are_explicit_typed_and_unique(self) -> None:
        for uses in (
            None, "raw_storage", {SourceUse.RAW_STORAGE}, [], (),
            [SourceUse.INTERNAL_RESEARCH], ["raw_storage", "raw_storage"],
            [SourceUse.RAW_STORAGE, "raw_storage"], ["raw_storage", "unknown"],
            ["raw_storage", 123],
        ):
            with self.subTest(uses=uses):
                with self.assertRaisesRegex(ValueError, "requested_uses"):
                    self.adapter.to_envelope(
                        RAW_CONTENT, metadata={**make_metadata(), "requested_uses": uses}
                    )

    def test_official_origin_does_not_infer_status(self) -> None:
        for status in EvidenceStatus:
            if status is EvidenceStatus.DENIED:
                continue
            for declared in (status, status.value):
                with self.subTest(status=declared):
                    envelope = self.adapter.to_envelope(
                        RAW_CONTENT,
                        metadata={**make_metadata(), "evidence_status": declared},
                    )
                    self.assertIs(envelope.evidence_status, status)
        for status in (None, "", "CONFIRMED", "unknown", SourceTier.PRIMARY):
            with self.subTest(status=status):
                with self.assertRaisesRegex(ValueError, "evidence_status"):
                    self.adapter.to_envelope(
                        RAW_CONTENT, metadata={**make_metadata(), "evidence_status": status}
                    )

    def test_all_timestamps_reject_naive_and_wrong_typed_values(self) -> None:
        for field in (
            "first_published_at", "last_updated_at", "retrieved_at", "available_to_model_at",
        ):
            for value in (
                timestamp(2).replace(tzinfo=None), "2026-01-02T12:00:00",
                "2026-01-02", date(2026, 1, 2), 123, True, "not-a-time",
            ):
                with self.subTest(field=field, value=value):
                    with self.assertRaisesRegex(ValueError, field):
                        self.adapter.to_envelope(
                            RAW_CONTENT, metadata={**make_metadata(), field: value}
                        )
        for field in ("first_published_at", "retrieved_at", "available_to_model_at"):
            with self.subTest(field=field, value=None):
                with self.assertRaisesRegex(ValueError, field):
                    self.adapter.to_envelope(
                        RAW_CONTENT, metadata={**make_metadata(), field: None}
                    )

    def test_effective_date_is_optional_and_separate_from_knowledge_timestamps(self) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        for effective in (None, "1900-01-01", "2024-02-29", "2026-01-02", "9999-12-31"):
            with self.subTest(effective_date=effective):
                envelope = self.adapter.to_envelope(
                    RAW_CONTENT,
                    metadata={**make_metadata(), "effective_date": effective},
                )
                generated = json.loads(envelope.metadata_json)["regulator_government"]
                self.assertEqual(generated["effective_date"], effective)
                self.assertEqual(envelope.evidence_id, original.evidence_id)
                for field in (
                    "first_published_at", "last_updated_at", "retrieved_at",
                    "available_to_model_at",
                ):
                    self.assertEqual(getattr(envelope, field), getattr(original, field))

    def test_effective_date_requires_exact_valid_civil_date_string(self) -> None:
        for effective in (
            "", " ", "2026-02-29", "1900-02-29", "0000-01-01", "2026-13-01",
            "2026-01-32", "2026-1-2", "20260102", "2026-W01-1",
            "2026-01-02T00:00:00Z", " 2026-01-02", "2026-01-02\n",
            date(2026, 1, 2), timestamp(2), 20260102, True,
        ):
            with self.subTest(effective_date=repr(effective)):
                with self.assertRaisesRegex(ValueError, "effective_date"):
                    self.adapter.to_envelope(
                        RAW_CONTENT,
                        metadata={**make_metadata(), "effective_date": effective},
                    )

    def test_effective_date_cannot_replace_required_knowledge_timestamps(self) -> None:
        for field in ("first_published_at", "retrieved_at", "available_to_model_at"):
            metadata = {**make_metadata(), "effective_date": "2026-01-02"}
            del metadata[field]
            with self.subTest(missing=field):
                with self.assertRaisesRegex(ValueError, field):
                    self.adapter.to_envelope(RAW_CONTENT, metadata=metadata)

    def test_document_type_is_an_opaque_preserved_declaration(self) -> None:
        for category in (SourceType.REGULATOR, SourceType.GOVERNMENT):
            adapter = RegulatorGovernmentAdapter(source_type=category)
            for declared_type in ("export_rule", "statistical_vintage", " Custom type:半導体/01 "):
                with self.subTest(category=category, document_type=declared_type):
                    envelope = adapter.to_envelope(
                        RAW_CONTENT,
                        metadata={**make_metadata(), "document_type": declared_type},
                    )
                    generated = json.loads(envelope.metadata_json)["regulator_government"]
                    self.assertEqual(generated["document_type"], declared_type)
                    self.assertIs(envelope.evidence_status, EvidenceStatus.REPORTED)

    def test_four_source_timestamps_remain_distinct(self) -> None:
        metadata = {**make_metadata(), "last_updated_at": "2026-01-02T10:00:00Z"}
        envelope = self.adapter.to_envelope(RAW_CONTENT, metadata=metadata)
        self.assertEqual(envelope.first_published_at, timestamp(2, 9))
        self.assertEqual(envelope.last_updated_at, timestamp(2, 10))
        self.assertEqual(envelope.retrieved_at, timestamp(2, 11))
        self.assertEqual(envelope.available_to_model_at, timestamp(2))
        for changes in (
            {"first_published_at": timestamp(2, 12)},
            {"last_updated_at": timestamp(2, 8)},
            {"last_updated_at": timestamp(2, 12)},
            {"available_to_model_at": timestamp(2, 10)},
        ):
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError):
                    self.adapter.to_envelope(
                        RAW_CONTENT, metadata={**make_metadata(), **changes}
                    )

    def test_repeated_hour_timestamps_are_compared_as_instants(self) -> None:
        zone = ZoneInfo("America/New_York")
        first_pass = datetime(2026, 11, 1, 1, 45, tzinfo=zone, fold=0)
        second_pass = datetime(2026, 11, 1, 1, 15, tzinfo=zone, fold=1)
        metadata = {
            **make_metadata(),
            "first_published_at": first_pass,
            "last_updated_at": first_pass,
            "retrieved_at": second_pass,
            "available_to_model_at": second_pass,
        }
        envelope = self.adapter.to_envelope(RAW_CONTENT, metadata=metadata)
        self.assertEqual(
            envelope.retrieved_at - envelope.first_published_at, timedelta(minutes=30)
        )
        self.assertIs(envelope.retrieved_at.tzinfo, timezone.utc)
        with self.assertRaises(ValueError):
            self.adapter.to_envelope(
                RAW_CONTENT, metadata={**metadata, "available_to_model_at": first_pass}
            )
        with self.assertRaises(ValueError):
            self.adapter.to_envelope(
                RAW_CONTENT,
                metadata={**metadata, "last_updated_at": second_pass, "retrieved_at": first_pass},
            )

    def test_provider_json_is_validated_and_preserved_without_overriding_provenance(self) -> None:
        for value in (
            None, {}, [], "[]", "null", "{", '{"bad": NaN}', '{"bad": Infinity}',
        ):
            with self.subTest(metadata_json=value):
                with self.assertRaisesRegex(ValueError, "metadata_json"):
                    self.adapter.to_envelope(
                        RAW_CONTENT, metadata={**make_metadata(), "metadata_json": value}
                    )
        provider_json = (
            '{ "source_tier": "social", "allowed_uses": ["redistribution"], '
            '"regulator_government": {"authority_id": "injected"} }'
        )
        envelope = self.adapter.to_envelope(
            RAW_CONTENT, metadata={**make_metadata(), "metadata_json": provider_json}
        )
        generated = json.loads(envelope.metadata_json)
        self.assertEqual(generated["provider_metadata_json"], provider_json)
        self.assertEqual(generated["regulator_government"]["authority_id"], "synthetic-authority")
        self.assertEqual(envelope.source_id, "synthetic-regulator")
        self.assertNotIn(SourceUse.REDISTRIBUTION, envelope.requested_uses)

    def test_raw_content_requires_nonblank_utf8_encodable_text(self) -> None:
        for content in (None, b"synthetic bytes", b"\xff", "", " \n\t", "bad \ud800"):
            with self.subTest(content=repr(content)):
                with self.assertRaisesRegex(ValueError, "raw_content"):
                    self.adapter.to_envelope(content, metadata=make_metadata())

    def test_document_versions_require_positive_python_integer(self) -> None:
        for version in (None, 0, -1, True, False, 1.0, 2.0, "2"):
            with self.subTest(version=version):
                with self.assertRaisesRegex(ValueError, "document_version"):
                    self.adapter.to_envelope(
                        RAW_CONTENT, metadata={**make_metadata(), "document_version": version}
                    )

    def test_in_place_revision_retains_family_and_provider_identity(self) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        revision = self.adapter.to_envelope(
            "Synthetic revised content at the same URL",
            metadata={
                **make_metadata(),
                "document_version": 2,
                "parent_evidence_id": original.evidence_id,
                "lineage_relation": "update",
            },
        )
        self.assertEqual(revision.evidence_id, original.evidence_id[:-1] + "2")
        self.assertEqual(revision.document_family_id, original.document_family_id)
        self.assertEqual(revision.provider_record_id, original.provider_record_id)
        self.assertEqual(revision.canonical_url, original.canonical_url)
        self.assertEqual(revision.parent_evidence_id, original.evidence_id)
        self.assertIs(revision.lineage_relation, LineageRelation.UPDATE)

    def test_new_document_correction_uses_explicit_root_and_parent(self) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        complete = correction_metadata(original)
        correction = self.adapter.to_envelope("Synthetic correction", metadata=complete)
        self.assertEqual(correction.document_family_id, original.document_family_id)
        self.assertNotEqual(correction.evidence_id, original.evidence_id)
        self.assertNotEqual(correction.provider_record_id, original.provider_record_id)
        self.assertEqual(correction.parent_evidence_id, original.evidence_id)
        self.assertIs(correction.lineage_relation, LineageRelation.CORRECTION)
        for field in ("root_document_id", "parent_evidence_id", "lineage_relation"):
            missing = dict(complete)
            del missing[field]
            with self.subTest(missing=field):
                with self.assertRaises(ValueError):
                    self.adapter.to_envelope("Synthetic correction", metadata=missing)
        unrelated = self.adapter.to_envelope(
            "Synthetic independent release",
            metadata={**make_metadata(), "document_id": "new-release"},
        )
        self.assertNotEqual(unrelated.document_family_id, original.document_family_id)

    def test_parent_and_relation_cannot_be_inferred_or_self_referential(self) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        for changes in (
            {"document_version": 2},
            {"document_version": 2, "parent_evidence_id": original.evidence_id},
            {"document_version": 2, "lineage_relation": "update"},
            {"parent_evidence_id": "other-parent", "lineage_relation": "update"},
            {"lineage_relation": "update"},
            {"root_document_id": "other-release"},
            {
                "document_version": 2,
                "parent_evidence_id": original.evidence_id[:-1] + "2",
                "lineage_relation": "update",
            },
        ):
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError):
                    self.adapter.to_envelope(
                        RAW_CONTENT, metadata={**make_metadata(), **changes}
                    )

    def test_correction_root_is_escaped_separately_from_current_document(self) -> None:
        original = self.adapter.to_envelope(
            RAW_CONTENT, metadata={**make_metadata(), "document_id": "root/a:b%"}
        )
        correction = self.adapter.to_envelope(
            "Synthetic correction",
            metadata={
                **correction_metadata(original),
                "root_document_id": "root/a:b%",
                "document_id": "correction/a:b%",
            },
        )
        self.assertEqual(correction.document_family_id, original.document_family_id)
        self.assertTrue(correction.document_family_id.endswith(":root%2Fa%3Ab%25"))
        self.assertTrue(correction.evidence_id.endswith(":correction%2Fa%3Ab%25:v1"))

    def test_all_explicit_lineage_relations_and_denial_status_rules(self) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        for relation in LineageRelation:
            status = EvidenceStatus.DENIED if relation is LineageRelation.DENIAL else EvidenceStatus.REPORTED
            for declared in (relation, relation.value):
                with self.subTest(relation=declared):
                    envelope = self.adapter.to_envelope(
                        RAW_CONTENT,
                        metadata={
                            **correction_metadata(original),
                            "lineage_relation": declared,
                            "evidence_status": status,
                        },
                    )
                    self.assertIs(envelope.lineage_relation, relation)
                    self.assertIs(envelope.evidence_status, status)
        for changes in (
            {"lineage_relation": "unknown"},
            {"lineage_relation": "denial", "evidence_status": "reported"},
            {"lineage_relation": "correction", "evidence_status": "denied"},
            {"parent_evidence_id": " "},
            {"parent_evidence_id": "bad\ud800"},
        ):
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError):
                    self.adapter.to_envelope(
                        RAW_CONTENT, metadata={**correction_metadata(original), **changes}
                    )
        with self.assertRaises(ValueError):
            self.adapter.to_envelope(
                RAW_CONTENT, metadata={**make_metadata(), "evidence_status": "denied"}
            )

    def test_metadata_schema_declares_public_fields_defaults_and_enum_values(self) -> None:
        schema_path = Path(__file__).resolve().parents[1] / "schemas/regulator_government_metadata.schema.json"
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertEqual(schema["type"], "object")
        self.assertIs(schema["additionalProperties"], False)
        self.assertEqual(set(schema["required"]), set(make_metadata()))
        properties = schema["properties"]
        self.assertEqual(
            set(properties),
            set(make_metadata()) | {
                "last_updated_at", "language", "metadata_json", "document_version",
                "root_document_id", "parent_evidence_id", "lineage_relation", "effective_date",
            },
        )
        self.assertEqual(
            set(properties["evidence_status"]["enum"]),
            {status.value for status in EvidenceStatus},
        )
        self.assertEqual(
            set(properties["lineage_relation"]["enum"]),
            {relation.value for relation in LineageRelation} | {None},
        )
        uses = properties["requested_uses"]
        self.assertEqual(set(uses["items"]["enum"]), {use.value for use in SourceUse})
        self.assertEqual(uses["contains"], {"const": "raw_storage"})
        self.assertIs(uses["uniqueItems"], True)
        self.assertEqual(properties["document_version"]["type"], "integer")
        self.assertEqual(properties["document_version"]["minimum"], 1)
        self.assertEqual(properties["document_version"]["default"], 1)
        self.assertEqual(properties["language"]["default"], "en")
        self.assertEqual(properties["metadata_json"]["default"], "{}")
        self.assertIsNone(properties["effective_date"]["default"])
        self.assertNotIn("source_type", properties)


class RegulatorGovernmentAdapterIngestionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "synthetic-regulator-government.sqlite3"
        self.repo = SQLiteResearchRepository(self.db_path)
        self.source = make_source()
        self.repo.append_source_definition(self.source)
        self.service = IngestionService(self.repo)
        self.adapter = RegulatorGovernmentAdapter(source_type=SourceType.REGULATOR)

    def tearDown(self) -> None:
        self.repo.close()
        self.temp_dir.cleanup()

    def test_original_revision_and_correction_round_trip_with_pit_visibility(self) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        revision = self.adapter.to_envelope(
            "Synthetic observed revision",
            metadata={
                **make_metadata(),
                "document_version": 2,
                "parent_evidence_id": original.evidence_id,
                "lineage_relation": "update",
                "last_updated_at": timestamp(2, 13),
                "retrieved_at": timestamp(2, 14),
                "available_to_model_at": timestamp(2, 15),
            },
        )
        correction = self.adapter.to_envelope(
            "Synthetic corrected capacity release", metadata=correction_metadata(revision)
        )
        envelopes = (original, revision, correction)
        for envelope in envelopes:
            self.assertTrue(self.service.ingest(envelope).inserted)
            self.assertFalse(self.service.ingest(envelope).inserted)
        self.repo.close()
        self.repo = SQLiteResearchRepository(self.db_path)
        self.assertEqual(self.repo.get_source_version(self.source.source_version_id), self.source)
        for envelope in envelopes:
            self.assertEqual(self.repo.get_ingestion_envelope(envelope.evidence_id), envelope)
            evidence = self.repo.get_evidence(envelope.evidence_id)
            self.assertEqual(evidence.raw_content, envelope.raw_content)
            self.assertEqual(evidence.content_hash, EvidenceRecord.sha256(envelope.raw_content))
            self.assertEqual(evidence.source_tier, SourceTier.PRIMARY)
            self.assertEqual(evidence.source_name, self.source.source_name)
            self.assertEqual(evidence.metadata_json, envelope.metadata_json)
            self.assertEqual(evidence.parent_evidence_id, envelope.parent_evidence_id)
            self.assertEqual(evidence.lineage_relation, envelope.lineage_relation)
            self.assertEqual(evidence.first_published_at, envelope.first_published_at)
            self.assertEqual(evidence.last_updated_at, envelope.last_updated_at)
            self.assertEqual(evidence.retrieved_at, envelope.retrieved_at)
            self.assertEqual(evidence.available_to_model_at, envelope.available_to_model_at)
            before = envelope.available_to_model_at - timedelta(microseconds=1)
            self.assertIsNone(self.repo.get_evidence(envelope.evidence_id, as_of=before))
            self.assertIsNone(self.repo.get_ingestion_envelope(envelope.evidence_id, as_of=before))
            self.assertEqual(
                self.repo.get_ingestion_envelope(
                    envelope.evidence_id, as_of=envelope.available_to_model_at
                ),
                envelope,
            )
        self.assertEqual(len(self.repo.list_evidence(as_of=original.available_to_model_at)), 1)
        self.assertEqual(len(self.repo.list_evidence(as_of=revision.available_to_model_at)), 2)
        self.assertEqual(len(self.repo.list_evidence()), 3)

    def test_equivalent_retry_is_idempotent_but_changed_payload_conflicts(self) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        result = self.service.ingest(original)
        normalized = self.adapter.to_envelope(
            RAW_CONTENT,
            metadata={
                **make_metadata(),
                "evidence_status": "reported",
                "requested_uses": ("internal_research", "raw_storage"),
                "root_document_id": DOCUMENT_ID,
                "document_version": 1,
            },
        )
        retry = self.service.ingest(normalized)
        self.assertFalse(retry.inserted)
        self.assertEqual(retry.record_id, result.record_id)
        for content, changes in (
            ("Synthetic changed content", {}),
            (RAW_CONTENT, {"title": "Changed title"}),
            (RAW_CONTENT, {"canonical_url": "https://regulator.example.test/moved"}),
            (RAW_CONTENT, {"retrieved_at": timestamp(2, 10)}),
            (RAW_CONTENT, {"metadata_json": '{"note": "changed"}'}),
            (RAW_CONTENT, {"document_type": "statistical-revision"}),
            (RAW_CONTENT, {"effective_date": "2026-01-01"}),
        ):
            with self.subTest(changes=changes, content=content):
                conflict = self.adapter.to_envelope(
                    content, metadata={**make_metadata(), **changes}
                )
                with self.assertRaises(ImmutableRecordConflict):
                    self.service.ingest(conflict)
        other_category = RegulatorGovernmentAdapter(source_type=SourceType.GOVERNMENT)
        with self.assertRaises(ImmutableRecordConflict):
            self.service.ingest(other_category.to_envelope(RAW_CONTENT, metadata=make_metadata()))
        self.assertEqual(len(self.repo.list_evidence()), 1)
        self.assertEqual(self.repo.get_ingestion_envelope(original.evidence_id), original)

    def test_both_categories_persist_explicit_license_and_adapter_provenance(self) -> None:
        for category in (SourceType.REGULATOR, SourceType.GOVERNMENT):
            with self.subTest(category=category):
                source = make_source(f"synthetic-{category.value}-roundtrip", category)
                self.repo.append_source_definition(source)
                adapter = RegulatorGovernmentAdapter(source_type=category)
                envelope = adapter.to_envelope(
                    f"Synthetic {category.value} supplied document",
                    metadata={
                        **make_metadata(),
                        "source_id": source.source_id,
                        "source_version_id": source.source_version_id,
                        "effective_date": "2027-01-01",
                    },
                )
                self.assertTrue(self.service.ingest(envelope).inserted)
                self.assertFalse(self.service.ingest(envelope).inserted)
                policy = self.repo.get_source_version(source.source_version_id)
                self.assertEqual(policy, source)
                self.assertEqual(policy.license_reference, source.license_reference)
                self.assertEqual(policy.redistribution_constraints, source.redistribution_constraints)
                self.assertEqual(policy.allowed_uses, source.allowed_uses)
                self.assertEqual(self.repo.get_ingestion_envelope(envelope.evidence_id), envelope)
                stored = self.repo.get_evidence(envelope.evidence_id)
                self.assertEqual(stored.metadata_json, envelope.metadata_json)
                self.assertEqual(stored.raw_content, envelope.raw_content)

    def test_retroactive_and_future_effective_dates_do_not_control_pit_visibility(self) -> None:
        for index, effective in enumerate(("2025-01-01", "2028-01-01")):
            envelope = self.adapter.to_envelope(
                f"Synthetic notice effective {effective}",
                metadata={
                    **make_metadata(),
                    "document_id": f"synthetic-effective-date-{index}",
                    "effective_date": effective,
                },
            )
            self.service.ingest(envelope)
            for cutoff in (
                envelope.first_published_at,
                envelope.retrieved_at,
                envelope.available_to_model_at - timedelta(microseconds=1),
            ):
                with self.subTest(effective=effective, cutoff=cutoff):
                    self.assertIsNone(self.repo.get_evidence(envelope.evidence_id, as_of=cutoff))
                    self.assertIsNone(
                        self.repo.get_ingestion_envelope(envelope.evidence_id, as_of=cutoff)
                    )
            self.assertIsNotNone(
                self.repo.get_evidence(envelope.evidence_id, as_of=envelope.available_to_model_at)
            )
        self.assertEqual(len(self.repo.list_evidence(as_of=timestamp(2))), 2)

    def test_earlier_effective_date_does_not_allow_event_to_reference_future_revision(self) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        self.service.ingest(original)
        correction = self.adapter.to_envelope(
            "Synthetic retroactively effective correction, learned later",
            metadata={**correction_metadata(original), "effective_date": "2025-12-01"},
        )
        self.service.ingest(correction)
        event = make_event(
            "synthetic-premature-policy-event",
            (original.evidence_id, correction.evidence_id),
            available_at=original.available_to_model_at,
        )
        with self.assertRaises(PointInTimeIntegrityError):
            self.repo.append_event(event)
        self.assertIsNone(self.repo.get_event(event.event_id))
        accepted = make_event(
            "synthetic-available-policy-event",
            (original.evidence_id, correction.evidence_id),
            available_at=correction.available_to_model_at,
        )
        self.assertTrue(self.repo.append_event(accepted).inserted)

    def test_denial_and_confirmation_preserve_original_and_explicit_lineage(self) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        denial = self.adapter.to_envelope(
            "Synthetic authority denial of an earlier interpretation",
            metadata={
                **correction_metadata(original),
                "document_id": "synthetic-denial",
                "evidence_status": "denied",
                "lineage_relation": "denial",
            },
        )
        confirmation = self.adapter.to_envelope(
            "Synthetic later confirmation retaining both earlier records",
            metadata={
                **correction_metadata(denial),
                "document_id": "synthetic-confirmation",
                "evidence_status": "confirmed",
                "lineage_relation": "confirmation",
                "first_published_at": timestamp(4, 8),
                "retrieved_at": timestamp(4, 10),
                "available_to_model_at": timestamp(4, 11),
            },
        )
        for envelope in (original, denial, confirmation):
            self.assertTrue(self.service.ingest(envelope).inserted)
        visible = self.repo.list_evidence(
            document_family_id=original.document_family_id, as_of=denial.available_to_model_at
        )
        self.assertEqual([item.evidence_status for item in visible], [
            EvidenceStatus.REPORTED, EvidenceStatus.DENIED,
        ])
        self.assertEqual(self.repo.get_evidence(original.evidence_id).raw_content, RAW_CONTENT)
        self.assertEqual(self.repo.get_evidence(denial.evidence_id).parent_evidence_id, original.evidence_id)
        self.assertEqual(self.repo.get_evidence(confirmation.evidence_id).parent_evidence_id, denial.evidence_id)

    def test_failed_receipt_rolls_back_revision_raw_content_lineage_and_provenance(self) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        self.service.ingest(original)
        revision = self.adapter.to_envelope(
            "Synthetic regulator correction", metadata=correction_metadata(original)
        )
        connection = self.repo._connection
        connection.execute("""
            CREATE TEMP TRIGGER synthetic_regulator_receipt_failure
            AFTER INSERT ON ingestion_records
            BEGIN
                SELECT RAISE(FAIL, 'synthetic receipt failure');
            END
        """)
        with self.assertRaisesRegex(sqlite3.IntegrityError, "synthetic receipt failure"):
            self.service.ingest(revision)
        self.assertFalse(connection.in_transaction)
        self.assertEqual(len(self.repo.list_evidence()), 1)
        self.assertIsNone(self.repo.get_evidence(revision.evidence_id))
        self.assertIsNone(self.repo.get_ingestion_envelope(revision.evidence_id))
        self.assertEqual(connection.execute("SELECT COUNT(*) FROM evidence_lineage").fetchone()[0], 0)
        connection.execute("DROP TRIGGER synthetic_regulator_receipt_failure")
        self.assertTrue(self.service.ingest(revision).inserted)

    def test_successful_ingestion_remains_inside_callers_rollback_boundary(self) -> None:
        envelope = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        connection = self.repo._connection
        connection.execute("BEGIN")
        self.assertTrue(self.service.ingest(envelope).inserted)
        self.assertTrue(connection.in_transaction)
        connection.rollback()
        self.assertIsNone(self.repo.get_evidence(envelope.evidence_id))
        self.assertIsNone(self.repo.get_ingestion_envelope(envelope.evidence_id))
        self.assertEqual(self.repo.get_source_version(self.source.source_version_id), self.source)

    def test_unchanged_content_cannot_be_relabelled_as_new_revision(self) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        self.service.ingest(original)
        correction = self.adapter.to_envelope(RAW_CONTENT, metadata=correction_metadata(original))
        with self.assertRaises(ImmutableRecordConflict):
            self.service.ingest(correction)
        self.assertEqual(len(self.repo.list_evidence()), 1)
        self.assertIsNone(self.repo.get_ingestion_envelope(correction.evidence_id))

    def test_duplicate_alias_preserves_input_but_revision_requires_canonical_parent(self) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        self.service.ingest(original)
        alias = replace(original, evidence_id="synthetic-regulator-input-alias")
        result = self.service.ingest(alias)
        self.assertFalse(result.inserted)
        self.assertEqual(result.record_id, original.evidence_id)
        self.assertEqual(result.duplicate_of, original.evidence_id)
        self.assertFalse(self.service.ingest(alias).inserted)
        self.assertEqual(self.repo.get_ingestion_envelope(alias.evidence_id), alias)
        self.assertIsNone(self.repo.get_evidence(alias.evidence_id))
        rejected = self.adapter.to_envelope(
            "Synthetic correction",
            metadata=correction_metadata(alias),
        )
        with self.assertRaises(ReferentialIntegrityError):
            self.service.ingest(rejected)
        self.assertIsNone(self.repo.get_ingestion_envelope(rejected.evidence_id))
        accepted = self.adapter.to_envelope(
            "Synthetic correction",
            metadata=correction_metadata(original),
        )
        self.assertTrue(self.service.ingest(accepted).inserted)
        self.assertEqual(
            self.repo.get_evidence(accepted.evidence_id).parent_evidence_id,
            original.evidence_id,
        )
        self.assertEqual(len(self.repo.list_evidence()), 2)

    def test_backdated_revision_observations_are_rejected_atomically(self) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        self.service.ingest(original)
        for retrieved, available in (
            (timestamp(2, 10), timestamp(2)),
            (timestamp(2, 11), timestamp(2, 11) + timedelta(minutes=30)),
        ):
            with self.subTest(retrieved=retrieved, available=available):
                correction = self.adapter.to_envelope(
                    "Synthetic backdated correction",
                    metadata={
                        **correction_metadata(original),
                        "first_published_at": timestamp(2, 9),
                        "retrieved_at": retrieved,
                        "available_to_model_at": available,
                    },
                )
                with self.assertRaises(PointInTimeIntegrityError):
                    self.service.ingest(correction)
                self.assertIsNone(self.repo.get_ingestion_envelope(correction.evidence_id))
        self.assertEqual(len(self.repo.list_evidence()), 1)

    def test_persisted_parent_must_match_family_authority_jurisdiction_and_source(self) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        self.service.ingest(original)
        other = make_source("synthetic-other-regulator")
        self.repo.append_source_definition(other)
        for changes in (
            {"parent_evidence_id": "missing-parent"},
            {"root_document_id": "another-root"},
            {"authority_id": "another-authority"},
            {"jurisdiction": "another-jurisdiction"},
            {"source_id": other.source_id, "source_version_id": other.source_version_id},
        ):
            with self.subTest(changes=changes):
                correction = self.adapter.to_envelope(
                    "Synthetic invalid lineage",
                    metadata={**correction_metadata(original), **changes},
                )
                with self.assertRaises(ReferentialIntegrityError):
                    self.service.ingest(correction)
                self.assertIsNone(self.repo.get_ingestion_envelope(correction.evidence_id))
        self.assertEqual(len(self.repo.list_evidence()), 1)

    def test_official_origin_and_license_class_do_not_grant_storage(self) -> None:
        for category in (SourceType.REGULATOR, SourceType.GOVERNMENT):
            adapter = RegulatorGovernmentAdapter(source_type=category)
            for license_class in (LicenseClass.SYNTHETIC, LicenseClass.PUBLIC_DOMAIN):
                source = replace(
                    make_source(f"synthetic-denied-{category.value}-{license_class.value}", category),
                    license_class=license_class,
                    allowed_uses=(SourceUse.INTERNAL_RESEARCH,),
                )
                self.repo.append_source_definition(source)
                envelope = adapter.to_envelope(
                    RAW_CONTENT,
                    metadata={
                        **make_metadata(),
                        "source_id": source.source_id,
                        "source_version_id": source.source_version_id,
                    },
                )
                with self.subTest(category=category, license_class=license_class):
                    with self.assertRaises(IngestionPolicyError):
                        self.service.ingest(envelope)
                    self.assertIsNone(self.repo.get_ingestion_envelope(envelope.evidence_id))
        self.assertEqual(self.repo.list_evidence(), ())

    def test_unpermitted_redistribution_fails_before_persistence(self) -> None:
        envelope = self.adapter.to_envelope(
            RAW_CONTENT,
            metadata={
                **make_metadata(),
                "requested_uses": ["raw_storage", "internal_research", "redistribution"],
            },
        )
        with self.assertRaises(IngestionPolicyError):
            self.service.ingest(envelope)
        self.assertEqual(self.repo.list_evidence(), ())
        self.assertIsNone(self.repo.get_ingestion_envelope(envelope.evidence_id))

    def test_disabled_and_out_of_window_sources_cannot_ingest(self) -> None:
        for index, changes in enumerate((
            {"enabled": False},
            {"active_from": timestamp(3)},
            {"active_until": timestamp(2, 11)},
            {"active_until": timestamp(2)},
        )):
            source = replace(make_source(f"synthetic-inactive-{index}"), **changes)
            self.repo.append_source_definition(source)
            envelope = self.adapter.to_envelope(
                RAW_CONTENT,
                metadata={
                    **make_metadata(),
                    "source_id": source.source_id,
                    "source_version_id": source.source_version_id,
                },
            )
            with self.subTest(changes=changes):
                with self.assertRaises(IngestionPolicyError):
                    self.service.ingest(envelope)
                self.assertIsNone(self.repo.get_ingestion_envelope(envelope.evidence_id))
        self.assertEqual(self.repo.list_evidence(), ())

    def test_source_policy_must_be_known_at_retrieval(self) -> None:
        source = replace(
            make_source("synthetic-future-policy"),
            retrieved_at=timestamp(2, 10),
            available_to_model_at=timestamp(2),
        )
        self.repo.append_source_definition(source)
        envelope = self.adapter.to_envelope(
            RAW_CONTENT,
            metadata={
                **make_metadata(),
                "source_id": source.source_id,
                "source_version_id": source.source_version_id,
            },
        )
        with self.assertRaises(PointInTimeIntegrityError):
            self.service.ingest(envelope)
        self.assertEqual(self.repo.list_evidence(), ())

    def test_policy_change_between_retrieval_and_availability_rejects_stale_pin(self) -> None:
        newer = replace(
            self.source,
            source_version_id="synthetic-regulator-policy-v2",
            supersedes_source_version_id=self.source.source_version_id,
            retrieved_at=timestamp(2, 11),
            available_to_model_at=timestamp(2, 11) + timedelta(minutes=30),
        )
        self.repo.append_source_definition(newer)
        envelope = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        with self.assertRaises(IngestionPolicyError):
            self.service.ingest(envelope)
        self.assertEqual(self.repo.list_evidence(), ())
        self.assertIsNone(self.repo.get_ingestion_envelope(envelope.evidence_id))

    def test_exact_accepted_retry_survives_later_policy_supersession(self) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        self.service.ingest(original)
        newer = replace(
            self.source,
            source_version_id="synthetic-regulator-policy-v2",
            supersedes_source_version_id=self.source.source_version_id,
            retrieved_at=timestamp(3),
            available_to_model_at=timestamp(3),
            enabled=False,
            allowed_uses=(),
        )
        self.repo.append_source_definition(newer)
        self.assertFalse(self.service.ingest(original).inserted)
        self.assertEqual(len(self.repo.list_evidence()), 1)
        self.assertEqual(self.repo.get_ingestion_envelope(original.evidence_id), original)


if __name__ == "__main__":
    unittest.main()
