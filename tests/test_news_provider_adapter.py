from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
from types import MappingProxyType
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

from causal_investment_engine import (
    ArticleFamilyService,
    ArticleRelationship,
    ArticleRelationType,
    EvidenceRecord,
    EvidenceStatus,
    IngestionAdapter,
    IngestionEnvelope,
    IngestionPolicyError,
    IngestionService,
    LicenseClass,
    LineageRelation,
    NewsProviderAdapter,
    SourceDefinition,
    SourceTier,
    SourceType,
    SourceUse,
)
from causal_investment_engine.news import NewsProviderAdapter as ModuleAdapter
from causal_investment_engine.repository import (
    ImmutableRecordConflict,
    PointInTimeIntegrityError,
    ReferentialIntegrityError,
    SQLiteResearchRepository,
)
from causal_investment_engine.repository.serialization import immutable_record_hash
from factories import make_event


RAW_CONTENT = "  Synthetic news: 半導体 café e\u0301 🧪\r\nSecond line\n\t "
STORY_ID = "capacity-2026-01"


def timestamp(day: int, hour: int = 12) -> datetime:
    return datetime(2026, 1, day, hour, tzinfo=timezone.utc)


def make_metadata() -> dict[str, object]:
    return {
        "source_id": "synthetic-news",
        "source_version_id": "synthetic-news-policy-v1",
        "provider_id": "synthetic-provider",
        "publisher_id": "synthetic-publisher",
        "story_id": STORY_ID,
        "title": "Synthetic semiconductor capacity report",
        "evidence_status": EvidenceStatus.REPORTED,
        "first_published_at": timestamp(2, 9),
        "retrieved_at": timestamp(2, 11),
        "available_to_model_at": timestamp(2),
        "requested_uses": ["raw_storage", SourceUse.INTERNAL_RESEARCH],
    }


def correction_metadata(parent: IngestionEnvelope) -> dict[str, object]:
    return {
        **make_metadata(),
        "story_id": "capacity-correction",
        "root_story_id": STORY_ID,
        "title": "Synthetic corrected capacity report",
        "first_published_at": timestamp(3, 8),
        "retrieved_at": timestamp(3, 10),
        "available_to_model_at": timestamp(3, 11),
        "parent_evidence_id": parent.evidence_id,
        "lineage_relation": LineageRelation.CORRECTION,
    }


def make_source(source_id: str = "synthetic-news") -> SourceDefinition:
    return SourceDefinition(
        source_id=source_id,
        source_version_id=f"{source_id}-policy-v1",
        source_name="Synthetic News Supply",
        source_tier=SourceTier.HIGH_TRUST_NEWS,
        source_type=SourceType.NEWS_PROVIDER,
        is_primary=False,
        license_class=LicenseClass.SYNTHETIC,
        allowed_uses=(SourceUse.RAW_STORAGE, SourceUse.INTERNAL_RESEARCH),
        license_reference="synthetic-news-policy-only",
        redistribution_constraints="Synthetic fixtures; redistribution prohibited",
        cadence="event-driven",
        provider="synthetic-provider",
        active_from=timestamp(1, 0),
        retrieved_at=timestamp(1, 8),
        available_to_model_at=timestamp(1, 9),
        enabled=True,
    )


class NewsProviderAdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.adapter = NewsProviderAdapter()

    def test_public_adapter_identity_is_fixed_and_read_only(self) -> None:
        self.assertIs(NewsProviderAdapter, ModuleAdapter)
        self.assertIsInstance(self.adapter, IngestionAdapter)
        self.assertIs(self.adapter.source_type, SourceType.NEWS_PROVIDER)
        self.assertEqual(self.adapter.adapter_name, "news-provider")
        self.assertEqual(self.adapter.adapter_version, "1")
        for name in ("source_type", "adapter_name", "adapter_version"):
            with self.subTest(name=name), self.assertRaises(AttributeError):
                setattr(self.adapter, name, "changed")

    def test_provider_only_locator_and_defaults_preserve_news_provenance(self) -> None:
        envelope = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        self.assertEqual(envelope.source_id, "synthetic-news")
        self.assertEqual(envelope.source_version_id, "synthetic-news-policy-v1")
        self.assertEqual(envelope.adapter_name, "news-provider")
        self.assertEqual(envelope.adapter_version, "1")
        self.assertEqual(envelope.language, "en")
        self.assertIsNone(envelope.canonical_url)
        self.assertIsNone(envelope.last_updated_at)
        self.assertIsNone(envelope.parent_evidence_id)
        self.assertIsNone(envelope.lineage_relation)
        self.assertIs(envelope.evidence_status, EvidenceStatus.REPORTED)
        self.assertEqual(
            envelope.document_family_id,
            "news:synthetic-news:synthetic-provider:synthetic-publisher:capacity-2026-01",
        )
        self.assertEqual(envelope.evidence_id, f"{envelope.document_family_id}:v1")
        self.assertEqual(
            envelope.provider_record_id,
            "news:synthetic-provider:synthetic-publisher:capacity-2026-01",
        )
        self.assertEqual(json.loads(envelope.metadata_json), {
            "news_provider": {
                "provider_id": "synthetic-provider",
                "publisher_id": "synthetic-publisher",
                "story_id": STORY_ID,
                "root_story_id": STORY_ID,
                "document_version": 1,
            },
            "provider_metadata_json": "{}",
        })

    def test_explicit_defaults_timezone_and_key_order_normalize_identically(self) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        offset = timezone(timedelta(hours=5, minutes=30))
        metadata = {
            **make_metadata(),
            "evidence_status": "reported",
            "requested_uses": ("internal_research", SourceUse.RAW_STORAGE),
            "first_published_at": timestamp(2, 9).astimezone(offset).isoformat(),
            "retrieved_at": "2026-01-02T11:00:00Z",
            "available_to_model_at": timestamp(2).astimezone(offset),
            "canonical_url": None,
            "root_story_id": STORY_ID,
            "document_version": 1,
            "language": "en",
            "last_updated_at": None,
            "parent_evidence_id": None,
            "lineage_relation": None,
            "metadata_json": "{}",
        }
        normalized = self.adapter.to_envelope(
            RAW_CONTENT, metadata=dict(reversed(tuple(metadata.items())))
        )
        self.assertEqual(normalized, original)
        self.assertEqual(immutable_record_hash(normalized), immutable_record_hash(original))

    def test_content_and_metadata_are_preserved_without_io_clock_or_hashing(self) -> None:
        metadata = make_metadata()
        metadata["metadata_json"] = '{ "attribution": "半導体", "nested": [1, true] }'
        before = deepcopy(metadata)
        with (
            patch("builtins.open", side_effect=AssertionError("filesystem")),
            patch("pathlib.Path.open", side_effect=AssertionError("filesystem")),
            patch("socket.create_connection", side_effect=AssertionError("network")),
            patch("urllib.request.urlopen", side_effect=AssertionError("network")),
            patch("time.time", side_effect=AssertionError("clock")),
            patch.object(EvidenceRecord, "sha256", side_effect=AssertionError("hash")),
        ):
            envelope = self.adapter.to_envelope(RAW_CONTENT, metadata=MappingProxyType(metadata))
        self.assertEqual(metadata, before)
        self.assertEqual(envelope.raw_content.encode("utf-8"), RAW_CONTENT.encode("utf-8"))
        self.assertEqual(json.loads(envelope.metadata_json)["provider_metadata_json"], metadata["metadata_json"])

    def test_opaque_identity_escapes_each_component_and_preserves_original_metadata(self) -> None:
        metadata = {
            **make_metadata(),
            "source_id": "synthetic news/a:b",
            "provider_id": " 半導体:A/B ",
            "publisher_id": " wire:%2F ",
            "story_id": "story?x=1#part%2F",
        }
        envelope = self.adapter.to_envelope(RAW_CONTENT, metadata=metadata)
        source = "synthetic%20news%2Fa%3Ab"
        provider = "%20%E5%8D%8A%E5%B0%8E%E4%BD%93%3AA%2FB%20"
        publisher = "%20wire%3A%252F%20"
        story = "story%3Fx%3D1%23part%252F"
        self.assertEqual(envelope.document_family_id, f"news:{source}:{provider}:{publisher}:{story}")
        self.assertEqual(envelope.evidence_id, f"news:{source}:{provider}:{publisher}:{story}:v1")
        self.assertEqual(envelope.provider_record_id, f"news:{provider}:{publisher}:{story}")
        generated = json.loads(envelope.metadata_json)["news_provider"]
        for field in ("provider_id", "publisher_id", "story_id"):
            self.assertEqual(generated[field], metadata[field])
        self.assertEqual(generated["root_story_id"], metadata["story_id"])
        for field, value in (("source_id", source), ("provider_id", provider), ("publisher_id", publisher), ("story_id", story)):
            with self.subTest(field=field):
                escaped_literal = self.adapter.to_envelope(RAW_CONTENT, metadata={**metadata, field: value})
                self.assertNotEqual(escaped_literal.evidence_id, envelope.evidence_id)

    def test_identity_does_not_collapse_case_spaces_unicode_or_delimiter_boundaries(self) -> None:
        for field in ("source_id", "provider_id", "publisher_id", "story_id"):
            identities = {
                self.adapter.to_envelope(RAW_CONTENT, metadata={**make_metadata(), field: value}).evidence_id
                for value in ("story", "Story", " story", "story ", "é", "e\u0301")
            }
            with self.subTest(field=field):
                self.assertEqual(len(identities), 6)
        first = self.adapter.to_envelope(RAW_CONTENT, metadata={**make_metadata(), "provider_id": "a:b", "publisher_id": "c"})
        second = self.adapter.to_envelope(RAW_CONTENT, metadata={**make_metadata(), "provider_id": "a", "publisher_id": "b:c"})
        self.assertNotEqual(first.evidence_id, second.evidence_id)

    def test_source_provider_and_publisher_each_scope_story_and_family(self) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        for field in ("source_id", "provider_id", "publisher_id"):
            other = self.adapter.to_envelope(RAW_CONTENT, metadata={**make_metadata(), field: "synthetic-other"})
            with self.subTest(field=field):
                self.assertNotEqual(other.evidence_id, original.evidence_id)
                self.assertNotEqual(other.document_family_id, original.document_family_id)
                self.assertEqual(other.provider_record_id == original.provider_record_id, field == "source_id")

    def test_identity_ignores_content_urls_status_and_observation_metadata(self) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        changed = self.adapter.to_envelope("Synthetic changed text", metadata={
            **make_metadata(), "source_version_id": "synthetic-news-policy-v2",
            "canonical_url": "https://archive.example.test/moved", "title": "Changed title",
            "evidence_status": "confirmed", "retrieved_at": timestamp(4, 11),
            "available_to_model_at": timestamp(4), "metadata_json": '{"attribution":"another wire"}',
        })
        self.assertEqual(changed.evidence_id, original.evidence_id)
        self.assertEqual(changed.document_family_id, original.document_family_id)
        self.assertEqual(changed.provider_record_id, original.provider_record_id)

    def test_required_metadata_fields_cannot_be_omitted(self) -> None:
        for field in make_metadata():
            metadata = make_metadata()
            del metadata[field]
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                self.adapter.to_envelope(RAW_CONTENT, metadata=metadata)

    def test_metadata_requires_mapping_and_rejects_unknown_or_override_fields(self) -> None:
        for metadata in (None, [], "{}", 1):
            with self.subTest(metadata=metadata), self.assertRaises(ValueError):
                self.adapter.to_envelope(RAW_CONTENT, metadata=metadata)
        for field in (
            "evidence_id", "document_family_id", "provider_record_id", "source_name", "source_tier",
            "source_type", "allowed_uses", "adapter_name", "adapter_version", "attribution",
            "syndicated_from", "independent_corroboration", "unexpected", 123,
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.adapter.to_envelope(RAW_CONTENT, metadata={**make_metadata(), field: "injected"})

    def test_declared_text_requires_nonblank_utf8_strings(self) -> None:
        for field in ("source_id", "source_version_id", "provider_id", "publisher_id", "story_id", "root_story_id", "title", "language"):
            for value in (None, "", " \t\n", 123, True, "bad\ud800"):
                with self.subTest(field=field, value=repr(value)), self.assertRaisesRegex(ValueError, field):
                    self.adapter.to_envelope(RAW_CONTENT, metadata={**make_metadata(), field: value})

    def test_valid_optional_urls_preserve_exact_caller_text(self) -> None:
        for url in (
            None, "http://news.example.test/story", "HTTPS://NEWS.EXAMPLE.TEST:443/a%2Fb?b=2&a=1#Details",
            "https://news.example.test/半導体?story=café", "https://news.example.test/a@b",
            "https://[2001:db8::1]:8443/story",
        ):
            with self.subTest(url=url):
                envelope = self.adapter.to_envelope(RAW_CONTENT, metadata={**make_metadata(), "canonical_url": url})
                self.assertEqual(envelope.canonical_url, url)
                self.assertTrue(envelope.provider_record_id)

    def test_invalid_urls_credentials_whitespace_and_controls_are_rejected(self) -> None:
        for url in (
            123, "", " ", "/story", "//news.example.test/story", "ftp://news.example.test/story",
            "https:///story", "https://", "https://:443/story", "https://news.example.test:invalid/story",
            "https://news.example.test:65536/story", "https://[bad-address]/story",
            "https://user@news.example.test/story", "https://user:password@news.example.test/story",
            "https://@news.example.test/story", " https://news.example.test/story", "https://news.example.test/story ",
            "https://news.example.test/st ory", "https://news.example.test/st\nory",
            "https://news.example.test/st\tory", "https://news.example.test/st\x00ory",
            "https://news.example.test/st\x7fory", "https://news.example.test/st\x80ory",
            "https://news.example.test/st\u00a0ory", "https://news.example.test/\ud800",
        ):
            with self.subTest(url=repr(url)), self.assertRaisesRegex(ValueError, "canonical_url"):
                self.adapter.to_envelope(RAW_CONTENT, metadata={**make_metadata(), "canonical_url": url})

    def test_requested_uses_are_explicit_unique_and_include_storage(self) -> None:
        for uses in (None, "raw_storage", {SourceUse.RAW_STORAGE}, [], (), [SourceUse.INTERNAL_RESEARCH], ["raw_storage", "raw_storage"], [SourceUse.RAW_STORAGE, "raw_storage"], ["raw_storage", "unknown"], ["raw_storage", 123]):
            with self.subTest(uses=uses), self.assertRaisesRegex(ValueError, "requested_uses"):
                self.adapter.to_envelope(RAW_CONTENT, metadata={**make_metadata(), "requested_uses": uses})

    def test_status_is_declared_and_never_inferred_from_content_or_attribution(self) -> None:
        for status in EvidenceStatus:
            if status is EvidenceStatus.DENIED:
                continue
            for declared in (status, status.value):
                with self.subTest(status=declared):
                    envelope = self.adapter.to_envelope(
                        "Synthetic headline says CONFIRMED and independently corroborated.",
                        metadata={**make_metadata(), "evidence_status": declared, "metadata_json": '{"syndicated_from":"wire", "corroborated":true}'},
                    )
                    self.assertIs(envelope.evidence_status, status)
        for status in (None, "", "CONFIRMED", "unknown", SourceTier.PRIMARY):
            with self.subTest(status=status), self.assertRaisesRegex(ValueError, "evidence_status"):
                self.adapter.to_envelope(RAW_CONTENT, metadata={**make_metadata(), "evidence_status": status})

    def test_timestamps_reject_naive_and_wrong_typed_inputs(self) -> None:
        for field in ("first_published_at", "last_updated_at", "retrieved_at", "available_to_model_at"):
            for value in (timestamp(2).replace(tzinfo=None), "2026-01-02T12:00:00", "2026-01-02", date(2026, 1, 2), 123, True, "not-a-time"):
                with self.subTest(field=field, value=value), self.assertRaisesRegex(ValueError, field):
                    self.adapter.to_envelope(RAW_CONTENT, metadata={**make_metadata(), field: value})
        for field in ("first_published_at", "retrieved_at", "available_to_model_at"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.adapter.to_envelope(RAW_CONTENT, metadata={**make_metadata(), field: None})

    def test_all_four_timestamps_remain_distinct_and_chronology_is_enforced(self) -> None:
        metadata = {**make_metadata(), "last_updated_at": timestamp(2, 10)}
        envelope = self.adapter.to_envelope(RAW_CONTENT, metadata=metadata)
        for field in ("first_published_at", "last_updated_at", "retrieved_at", "available_to_model_at"):
            self.assertEqual(getattr(envelope, field), metadata[field])
        for changes in (
            {"first_published_at": timestamp(2)}, {"last_updated_at": timestamp(2, 8)},
            {"last_updated_at": timestamp(2)}, {"available_to_model_at": timestamp(2, 10)},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.adapter.to_envelope(RAW_CONTENT, metadata={**make_metadata(), **changes})

    def test_dst_fold_ordering_uses_absolute_instants(self) -> None:
        zone = ZoneInfo("America/New_York")
        earlier = datetime(2026, 11, 1, 1, 45, tzinfo=zone, fold=0)
        later = datetime(2026, 11, 1, 1, 15, tzinfo=zone, fold=1)
        metadata = {**make_metadata(), "first_published_at": earlier, "retrieved_at": later, "available_to_model_at": later}
        envelope = self.adapter.to_envelope(RAW_CONTENT, metadata=metadata)
        self.assertEqual(envelope.first_published_at, earlier.astimezone(timezone.utc))
        self.assertEqual(envelope.retrieved_at, later.astimezone(timezone.utc))
        with self.assertRaises(ValueError):
            self.adapter.to_envelope(RAW_CONTENT, metadata={**metadata, "available_to_model_at": earlier})

    def test_raw_content_and_provider_json_are_strict_and_not_parsed_as_claims(self) -> None:
        for content in (None, b"synthetic", "", " \t\n", "bad\ud800"):
            with self.subTest(content=repr(content)), self.assertRaises(ValueError):
                self.adapter.to_envelope(content, metadata=make_metadata())
        for value in (None, {}, "", "not-json", "[]", "null", "true", "1", '{"x":NaN}', '{"x":Infinity}', '{"x":-Infinity}', "bad\ud800"):
            with self.subTest(metadata=repr(value)), self.assertRaises(ValueError):
                self.adapter.to_envelope(RAW_CONTENT, metadata={**make_metadata(), "metadata_json": value})
        provider_json = '{ "news_provider": {"publisher_id":"cannot override"}, "allowed_uses":["redistribution"] }'
        envelope = self.adapter.to_envelope(RAW_CONTENT, metadata={**make_metadata(), "metadata_json": provider_json})
        generated = json.loads(envelope.metadata_json)
        self.assertEqual(generated["news_provider"]["publisher_id"], "synthetic-publisher")
        self.assertEqual(generated["provider_metadata_json"], provider_json)
        self.assertNotIn(SourceUse.REDISTRIBUTION, envelope.requested_uses)

    def test_version_must_be_a_positive_integer_and_needs_explicit_lineage(self) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        for version in (None, True, False, 0, -1, 1.0, 2.0, "2"):
            with self.subTest(version=version), self.assertRaisesRegex(ValueError, "document_version"):
                self.adapter.to_envelope(RAW_CONTENT, metadata={**make_metadata(), "document_version": version})
        revision = self.adapter.to_envelope("Synthetic version two", metadata={
            **make_metadata(), "document_version": 2, "parent_evidence_id": original.evidence_id, "lineage_relation": "update",
        })
        self.assertEqual(revision.document_family_id, original.document_family_id)
        self.assertEqual(revision.provider_record_id, original.provider_record_id)
        self.assertEqual(revision.evidence_id, original.evidence_id[:-1] + "2")

    def test_new_story_revision_requires_root_parent_and_relation(self) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        complete = correction_metadata(original)
        correction = self.adapter.to_envelope("Synthetic correction", metadata=complete)
        self.assertEqual(correction.document_family_id, original.document_family_id)
        self.assertNotEqual(correction.evidence_id, original.evidence_id)
        self.assertNotEqual(correction.provider_record_id, original.provider_record_id)
        for field in ("root_story_id", "parent_evidence_id", "lineage_relation"):
            missing = dict(complete)
            del missing[field]
            with self.subTest(missing=field), self.assertRaises(ValueError):
                self.adapter.to_envelope("Synthetic correction", metadata=missing)
        unrelated = self.adapter.to_envelope(RAW_CONTENT, metadata={**make_metadata(), "story_id": "unrelated"})
        self.assertNotEqual(unrelated.document_family_id, original.document_family_id)

    def test_missing_mismatched_and_self_referential_lineage_is_rejected(self) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        for changes in (
            {"document_version": 2}, {"document_version": 2, "parent_evidence_id": original.evidence_id},
            {"document_version": 2, "lineage_relation": "update"}, {"lineage_relation": "update"},
            {"parent_evidence_id": "parent", "lineage_relation": "update"}, {"root_story_id": "another-root"},
            {"document_version": 2, "parent_evidence_id": original.evidence_id[:-1] + "2", "lineage_relation": "update"},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.adapter.to_envelope(RAW_CONTENT, metadata={**make_metadata(), **changes})

    def test_root_and_current_story_are_escaped_independently(self) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata={**make_metadata(), "story_id": "root/a:b%"})
        correction = self.adapter.to_envelope("Synthetic correction", metadata={
            **correction_metadata(original), "root_story_id": "root/a:b%", "story_id": "correction/a:b%",
        })
        self.assertEqual(correction.document_family_id, original.document_family_id)
        self.assertTrue(correction.document_family_id.endswith(":root%2Fa%3Ab%25"))
        self.assertTrue(correction.evidence_id.endswith(":correction%2Fa%3Ab%25:v1"))

    def test_explicit_relations_and_denial_status_must_agree(self) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        for relation in LineageRelation:
            status = EvidenceStatus.DENIED if relation is LineageRelation.DENIAL else EvidenceStatus.REPORTED
            for declared in (relation, relation.value):
                envelope = self.adapter.to_envelope(RAW_CONTENT, metadata={
                    **correction_metadata(original), "lineage_relation": declared, "evidence_status": status,
                })
                self.assertIs(envelope.lineage_relation, relation)
                self.assertIs(envelope.evidence_status, status)
        for changes in (
            {"lineage_relation": "unknown"}, {"lineage_relation": "denial", "evidence_status": "reported"},
            {"lineage_relation": "correction", "evidence_status": "denied"},
            {"parent_evidence_id": " "}, {"parent_evidence_id": "bad\ud800"},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.adapter.to_envelope(RAW_CONTENT, metadata={**correction_metadata(original), **changes})
        with self.assertRaises(ValueError):
            self.adapter.to_envelope(RAW_CONTENT, metadata={**make_metadata(), "evidence_status": "denied"})

    def test_metadata_schema_documents_additive_public_contract(self) -> None:
        path = Path(__file__).resolve().parents[1] / "schemas/news_provider_metadata.schema.json"
        schema = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertEqual(schema["type"], "object")
        self.assertIs(schema["additionalProperties"], False)
        self.assertEqual(set(schema["required"]), set(make_metadata()))
        properties = schema["properties"]
        self.assertEqual(set(properties), set(make_metadata()) | {
            "canonical_url", "last_updated_at", "language", "metadata_json", "document_version",
            "root_story_id", "parent_evidence_id", "lineage_relation",
        })
        self.assertEqual(set(properties["evidence_status"]["enum"]), {s.value for s in EvidenceStatus})
        self.assertEqual(set(properties["lineage_relation"]["enum"]), {r.value for r in LineageRelation} | {None})
        uses = properties["requested_uses"]
        self.assertEqual(set(uses["items"]["enum"]), {u.value for u in SourceUse})
        self.assertEqual(uses["contains"], {"const": "raw_storage"})
        self.assertIs(uses["uniqueItems"], True)
        self.assertEqual(properties["document_version"]["type"], "integer")
        self.assertEqual(properties["document_version"]["minimum"], 1)
        self.assertEqual(properties["document_version"]["default"], 1)
        self.assertEqual(properties["language"]["default"], "en")
        self.assertEqual(properties["metadata_json"]["default"], "{}")


class NewsProviderAdapterIngestionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "synthetic-news.sqlite3"
        self.repo = SQLiteResearchRepository(self.db_path)
        self.source = make_source()
        self.repo.append_source_definition(self.source)
        self.service = IngestionService(self.repo)
        self.adapter = NewsProviderAdapter()

    def tearDown(self) -> None:
        self.repo.close()
        self.temp_dir.cleanup()

    def test_original_same_story_revision_and_correction_round_trip_point_in_time(self) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        revision = self.adapter.to_envelope("Synthetic observed revision", metadata={
            **make_metadata(), "document_version": 2, "parent_evidence_id": original.evidence_id,
            "lineage_relation": "update", "last_updated_at": timestamp(2, 13),
            "retrieved_at": timestamp(2, 14), "available_to_model_at": timestamp(2, 15),
        })
        correction = self.adapter.to_envelope("Synthetic corrected report", metadata=correction_metadata(revision))
        for envelope in (original, revision, correction):
            self.assertTrue(self.service.ingest(envelope).inserted)
            self.assertFalse(self.service.ingest(envelope).inserted)
        self.repo.close()
        self.repo = SQLiteResearchRepository(self.db_path)
        self.assertEqual(self.repo.get_source_version(self.source.source_version_id), self.source)
        for envelope in (original, revision, correction):
            self.assertEqual(self.repo.get_ingestion_envelope(envelope.evidence_id), envelope)
            evidence = self.repo.get_evidence(envelope.evidence_id)
            for field in (
                "raw_content", "canonical_url", "provider_record_id", "metadata_json", "parent_evidence_id",
                "lineage_relation", "first_published_at", "last_updated_at", "retrieved_at", "available_to_model_at",
            ):
                self.assertEqual(getattr(evidence, field), getattr(envelope, field))
            self.assertEqual(evidence.content_hash, EvidenceRecord.sha256(envelope.raw_content))
            self.assertEqual(evidence.source_name, self.source.source_name)
            self.assertIs(evidence.source_tier, SourceTier.HIGH_TRUST_NEWS)
            before = envelope.available_to_model_at - timedelta(microseconds=1)
            self.assertIsNone(self.repo.get_evidence(envelope.evidence_id, as_of=before))
            self.assertIsNone(self.repo.get_ingestion_envelope(envelope.evidence_id, as_of=before))
            self.assertEqual(self.repo.get_ingestion_envelope(envelope.evidence_id, as_of=envelope.available_to_model_at), envelope)
        self.assertEqual(len(self.repo.list_evidence(as_of=original.available_to_model_at)), 1)
        self.assertEqual(len(self.repo.list_evidence(as_of=revision.available_to_model_at)), 2)
        self.assertEqual(len(self.repo.list_evidence()), 3)

    def test_exact_retry_succeeds_and_changed_content_or_provenance_conflicts(self) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        self.service.ingest(original)
        equivalent = self.adapter.to_envelope(RAW_CONTENT, metadata={
            **make_metadata(), "evidence_status": "reported", "requested_uses": ("internal_research", "raw_storage"),
            "canonical_url": None, "root_story_id": STORY_ID, "document_version": 1,
        })
        self.assertFalse(self.service.ingest(equivalent).inserted)
        for content, changes in (
            ("Synthetic changed content", {}), (RAW_CONTENT, {"title": "Changed title"}),
            (RAW_CONTENT, {"canonical_url": "https://news.example.test/story"}),
            (RAW_CONTENT, {"retrieved_at": timestamp(2, 10)}),
            (RAW_CONTENT, {"metadata_json": '{"attribution":"changed"}'}),
            (RAW_CONTENT, {"evidence_status": "corroborated"}),
        ):
            with self.subTest(changes=changes), self.assertRaises(ImmutableRecordConflict):
                self.service.ingest(self.adapter.to_envelope(content, metadata={**make_metadata(), **changes}))
        self.assertEqual(len(self.repo.list_evidence()), 1)
        self.assertEqual(self.repo.get_ingestion_envelope(original.evidence_id), original)

    def test_unchanged_text_cannot_be_relabelled_as_revision(self) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        self.service.ingest(original)
        correction = self.adapter.to_envelope(RAW_CONTENT, metadata=correction_metadata(original))
        with self.assertRaises(ImmutableRecordConflict):
            self.service.ingest(correction)
        self.assertEqual(len(self.repo.list_evidence()), 1)
        self.assertIsNone(self.repo.get_ingestion_envelope(correction.evidence_id))

    def test_denial_and_confirmation_keep_history_and_cannot_enter_earlier_event(self) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        denial = self.adapter.to_envelope("Synthetic later denial of the original claim", metadata={
            **correction_metadata(original), "story_id": "synthetic-denial", "evidence_status": "denied", "lineage_relation": "denial",
        })
        confirmation = self.adapter.to_envelope("Synthetic later confirmation", metadata={
            **correction_metadata(denial), "story_id": "synthetic-confirmation", "evidence_status": "confirmed",
            "lineage_relation": "confirmation", "first_published_at": timestamp(4, 8),
            "retrieved_at": timestamp(4, 10), "available_to_model_at": timestamp(4, 11),
        })
        for envelope in (original, denial, confirmation):
            self.service.ingest(envelope)
        early = self.repo.list_evidence(document_family_id=original.document_family_id, as_of=denial.available_to_model_at)
        self.assertEqual([e.evidence_status for e in early], [EvidenceStatus.REPORTED, EvidenceStatus.DENIED])
        self.assertEqual(self.repo.get_evidence(original.evidence_id).raw_content, RAW_CONTENT)
        self.assertEqual(self.repo.get_evidence(confirmation.evidence_id).parent_evidence_id, denial.evidence_id)
        event = make_event("synthetic-premature-news-event", (original.evidence_id, denial.evidence_id), available_at=original.available_to_model_at)
        with self.assertRaises(PointInTimeIntegrityError):
            self.repo.append_event(event)
        self.assertIsNone(self.repo.get_event(event.event_id))

    def test_parent_must_match_source_provider_publisher_family_and_be_persisted(self) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        self.service.ingest(original)
        other_source = make_source("synthetic-other-news")
        self.repo.append_source_definition(other_source)
        for changes in (
            {"parent_evidence_id": "missing-parent"}, {"root_story_id": "another-root"},
            {"provider_id": "another-provider"}, {"publisher_id": "another-publisher"},
            {"source_id": other_source.source_id, "source_version_id": other_source.source_version_id},
        ):
            revision = self.adapter.to_envelope("Synthetic invalid lineage", metadata={**correction_metadata(original), **changes})
            with self.subTest(changes=changes), self.assertRaises(ReferentialIntegrityError):
                self.service.ingest(revision)
            self.assertIsNone(self.repo.get_ingestion_envelope(revision.evidence_id))
        self.assertEqual(len(self.repo.list_evidence()), 1)

    def test_backdated_revision_observations_fail_without_persistence(self) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        self.service.ingest(original)
        for retrieved, available in ((timestamp(2, 10), timestamp(2)), (timestamp(2, 11), timestamp(2, 11) + timedelta(minutes=30))):
            revision = self.adapter.to_envelope("Synthetic backdated revision", metadata={
                **correction_metadata(original), "first_published_at": timestamp(2, 9), "retrieved_at": retrieved, "available_to_model_at": available,
            })
            with self.subTest(retrieved=retrieved, available=available), self.assertRaises(PointInTimeIntegrityError):
                self.service.ingest(revision)
            self.assertIsNone(self.repo.get_ingestion_envelope(revision.evidence_id))
        self.assertEqual(len(self.repo.list_evidence()), 1)

    def test_storage_and_redistribution_permissions_are_never_inferred_from_news_metadata(self) -> None:
        restricted = replace(make_source("synthetic-no-storage"), allowed_uses=(SourceUse.INTERNAL_RESEARCH,))
        self.repo.append_source_definition(restricted)
        for metadata in (
            {**make_metadata(), "source_id": restricted.source_id, "source_version_id": restricted.source_version_id},
            {**make_metadata(), "requested_uses": ["raw_storage", "internal_research", "redistribution"]},
        ):
            envelope = self.adapter.to_envelope(RAW_CONTENT, metadata={**metadata, "metadata_json": '{"license":"public domain", "redistribution":true}'})
            with self.subTest(source=envelope.source_id), self.assertRaises(IngestionPolicyError):
                self.service.ingest(envelope)
            self.assertIsNone(self.repo.get_ingestion_envelope(envelope.evidence_id))
        self.assertEqual(self.repo.list_evidence(), ())

    def test_disabled_and_out_of_window_news_sources_cannot_ingest(self) -> None:
        for index, changes in enumerate(({"enabled": False}, {"active_from": timestamp(3)}, {"active_until": timestamp(2, 11)}, {"active_until": timestamp(2)})):
            source = replace(make_source(f"synthetic-inactive-news-{index}"), **changes)
            self.repo.append_source_definition(source)
            envelope = self.adapter.to_envelope(RAW_CONTENT, metadata={**make_metadata(), "source_id": source.source_id, "source_version_id": source.source_version_id})
            with self.subTest(changes=changes), self.assertRaises(IngestionPolicyError):
                self.service.ingest(envelope)
            self.assertIsNone(self.repo.get_ingestion_envelope(envelope.evidence_id))
        self.assertEqual(self.repo.list_evidence(), ())

    def test_future_policy_and_stale_pin_fail_before_raw_storage(self) -> None:
        future = replace(make_source("synthetic-future-news-policy"), retrieved_at=timestamp(2, 10), available_to_model_at=timestamp(2))
        self.repo.append_source_definition(future)
        envelope = self.adapter.to_envelope(RAW_CONTENT, metadata={**make_metadata(), "source_id": future.source_id, "source_version_id": future.source_version_id})
        with self.assertRaises(PointInTimeIntegrityError):
            self.service.ingest(envelope)
        newer = replace(self.source, source_version_id="synthetic-news-policy-v2", supersedes_source_version_id=self.source.source_version_id,
                        retrieved_at=timestamp(2, 11), available_to_model_at=timestamp(2, 11) + timedelta(minutes=30))
        self.repo.append_source_definition(newer)
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        with self.assertRaises(IngestionPolicyError):
            self.service.ingest(original)
        self.assertIsNone(self.repo.get_ingestion_envelope(envelope.evidence_id))
        self.assertIsNone(self.repo.get_ingestion_envelope(original.evidence_id))
        self.assertEqual(self.repo.list_evidence(), ())

    def test_exact_accepted_retry_survives_later_policy_supersession(self) -> None:
        envelope = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        self.service.ingest(envelope)
        disabled = replace(self.source, source_version_id="synthetic-news-policy-v2", supersedes_source_version_id=self.source.source_version_id,
                           retrieved_at=timestamp(3), available_to_model_at=timestamp(3), enabled=False, allowed_uses=())
        self.repo.append_source_definition(disabled)
        self.assertFalse(self.service.ingest(envelope).inserted)
        self.assertEqual(self.repo.get_ingestion_envelope(envelope.evidence_id), envelope)
        self.assertEqual(self.repo.get_source_version(self.source.source_version_id), self.source)
        self.assertEqual(len(self.repo.list_evidence()), 1)

    def test_repeated_and_attributed_stories_do_not_automatically_create_relationships(self) -> None:
        envelopes = []
        for index, changes in enumerate(({}, {"publisher_id": "synthetic-republisher"}, {"provider_id": "synthetic-second-provider"}, {"story_id": "synthetic-repeat"})):
            envelope = self.adapter.to_envelope(RAW_CONTENT, metadata={
                **make_metadata(), **changes,
                "metadata_json": '{ "syndicated_from":"synthetic-wire", "independent_corroboration":true }',
            })
            self.assertTrue(self.service.ingest(envelope).inserted)
            envelopes.append(envelope)
        self.assertEqual(len({e.document_family_id for e in envelopes}), 4)
        self.assertEqual(self.repo.list_article_relationships(), ())
        families = self.repo.list_article_families(as_of=timestamp(2))
        self.assertEqual({f.evidence_ids for f in families}, {(e.evidence_id,) for e in envelopes})
        self.assertTrue(all(e.evidence_status is EvidenceStatus.REPORTED for e in self.repo.list_evidence()))

    def test_explicit_exact_copy_grouping_preserves_status_and_license_provenance(self) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        other_source = replace(make_source("synthetic-redistributable-news"), allowed_uses=(SourceUse.RAW_STORAGE, SourceUse.INTERNAL_RESEARCH, SourceUse.REDISTRIBUTION), redistribution_constraints="Synthetic redistribution permitted.")
        self.repo.append_source_definition(other_source)
        copy = self.adapter.to_envelope(RAW_CONTENT, metadata={**make_metadata(), "source_id": other_source.source_id, "source_version_id": other_source.source_version_id, "requested_uses": ["raw_storage", "internal_research", "redistribution"]})
        for envelope in (original, copy):
            self.service.ingest(envelope)
        before = self.repo.list_evidence()
        results = ArticleFamilyService(self.repo).record_exact_copies((original.evidence_id, copy.evidence_id), observed_at=timestamp(2, 13), available_to_model_at=timestamp(2, 14))
        self.assertEqual(len(results), 1)
        self.assertIs(self.repo.list_article_relationships()[0].relation_type, ArticleRelationType.EXACT_COPY)
        self.assertEqual(self.repo.list_evidence(), before)
        self.assertTrue(all(e.evidence_status is EvidenceStatus.REPORTED for e in before))
        self.assertEqual(self.repo.get_source_version(self.source.source_version_id), self.source)
        self.assertEqual(self.repo.get_source_version(other_source.source_version_id), other_source)
        for envelope in (original, copy):
            self.assertEqual(self.repo.get_ingestion_envelope(envelope.evidence_id), envelope)
        self.assertEqual(len(self.repo.list_article_families(as_of=timestamp(2, 13))), 2)
        self.assertEqual(len(self.repo.list_article_families(as_of=timestamp(2, 14))), 1)

    def test_declared_syndication_requires_persisted_basis_and_its_own_availability(self) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        copy = self.adapter.to_envelope("Synthetic republished story with different formatting", metadata={**make_metadata(), "publisher_id": "synthetic-republisher"})
        basis = self.adapter.to_envelope("Synthetic supplied attribution explicitly links the two stories", metadata={
            **make_metadata(), "story_id": "synthetic-attribution-basis", "first_published_at": timestamp(3, 9),
            "retrieved_at": timestamp(3, 11), "available_to_model_at": timestamp(3),
        })
        for envelope in (original, copy, basis):
            self.service.ingest(envelope)
        relationship = ArticleRelationship(
            relationship_id="synthetic-declared-news-syndication", evidence_id=copy.evidence_id,
            related_evidence_id=original.evidence_id, relation_type=ArticleRelationType.DECLARED_SYNDICATION,
            basis_evidence_id=basis.evidence_id, observed_at=timestamp(3, 13), available_to_model_at=timestamp(4),
            method="synthetic-explicit-attribution-review", method_version="fixture-1",
        )
        with self.assertRaises(ReferentialIntegrityError):
            self.repo.append_article_relationship(replace(relationship, basis_evidence_id="missing-basis"))
        with self.assertRaises(PointInTimeIntegrityError):
            self.repo.append_article_relationship(replace(relationship, observed_at=timestamp(2, 13), available_to_model_at=timestamp(2, 14)))
        self.assertEqual(self.repo.list_article_relationships(), ())
        self.assertTrue(self.repo.append_article_relationship(relationship).inserted)
        self.assertFalse(self.repo.append_article_relationship(relationship).inserted)
        self.assertEqual(self.repo.list_article_relationships(as_of=timestamp(3, 13)), ())
        self.assertEqual(self.repo.list_article_relationships(as_of=timestamp(4)), (relationship,))
        self.assertEqual(len(self.repo.list_article_families(as_of=timestamp(3, 13))), 3)
        families = self.repo.list_article_families(as_of=timestamp(4))
        self.assertEqual({f.evidence_ids for f in families}, {tuple(sorted((original.evidence_id, copy.evidence_id))), (basis.evidence_id,)})
        self.assertTrue(all(e.evidence_status is EvidenceStatus.REPORTED for e in self.repo.list_evidence()))


if __name__ == "__main__":
    unittest.main()
