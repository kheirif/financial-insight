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
    EvidenceRecord,
    EvidenceStatus,
    IngestionAdapter,
    IngestionEnvelope,
    IngestionPolicyError,
    IngestionService,
    LicenseClass,
    LineageRelation,
    SECFilingAdapter,
    SourceDefinition,
    SourceTier,
    SourceType,
    SourceUse,
)
from causal_investment_engine.repository import (
    ImmutableRecordConflict,
    PointInTimeIntegrityError,
    ReferentialIntegrityError,
    SQLiteResearchRepository,
)
from causal_investment_engine.repository.serialization import immutable_record_hash
from causal_investment_engine.sec_filings import SECFilingAdapter as ModuleAdapter


RAW_CONTENT = "  Synthetic 半導体 café e\u0301 🧪\r\nSecond line\n\t "
ACCESSION = "0000009999-26-000001"
AMENDMENT_ACCESSION = "0000009999-26-000002"
PRIMARY_DOCUMENT = "synthetic-10k.htm"


def timestamp(day: int, hour: int = 12) -> datetime:
    return datetime(2026, 1, day, hour, tzinfo=timezone.utc)


def make_metadata() -> dict[str, object]:
    return {
        "source_id": "synthetic-sec",
        "source_version_id": "synthetic-sec-policy-v1",
        "cik": 1234,
        "accession_number": ACCESSION,
        "primary_document": PRIMARY_DOCUMENT,
        "form": "10-K",
        "title": "Synthetic semiconductor filing",
        "evidence_status": EvidenceStatus.REPORTED,
        "first_published_at": timestamp(2, 9),
        "retrieved_at": timestamp(2, 11),
        "available_to_model_at": timestamp(2),
        "requested_uses": ["raw_storage", SourceUse.INTERNAL_RESEARCH],
    }


def amendment_metadata(parent: IngestionEnvelope) -> dict[str, object]:
    return {
        **make_metadata(),
        "accession_number": AMENDMENT_ACCESSION,
        "primary_document": "synthetic-10k_a.htm",
        "form": "10-K/A",
        "title": "Synthetic amendment",
        "first_published_at": timestamp(3, 8),
        "retrieved_at": timestamp(3, 10),
        "available_to_model_at": timestamp(3, 11),
        "root_accession_number": ACCESSION,
        "root_primary_document": PRIMARY_DOCUMENT,
        "parent_evidence_id": parent.evidence_id,
        "lineage_relation": LineageRelation.CORRECTION,
    }


def make_source(source_id: str = "synthetic-sec") -> SourceDefinition:
    return SourceDefinition(
        source_id=source_id,
        source_version_id=f"{source_id}-policy-v1",
        source_name="Synthetic SEC source",
        source_tier=SourceTier.PRIMARY,
        source_type=SourceType.SEC_FILING,
        is_primary=True,
        license_class=LicenseClass.SYNTHETIC,
        allowed_uses=(SourceUse.RAW_STORAGE, SourceUse.INTERNAL_RESEARCH),
        license_reference="synthetic-sec-policy",
        redistribution_constraints="Synthetic fixtures; no redistribution requested",
        cadence="event-driven",
        canonical_domain="www.sec.gov",
        active_from=timestamp(1, 0),
        retrieved_at=timestamp(1, 8),
        available_to_model_at=timestamp(1, 9),
        enabled=True,
    )


class SECFilingAdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.adapter = SECFilingAdapter()

    def test_public_adapter_identity_and_default_sec_metadata(self) -> None:
        self.assertIs(SECFilingAdapter, ModuleAdapter)
        self.assertIsInstance(self.adapter, IngestionAdapter)
        self.assertIs(self.adapter.source_type, SourceType.SEC_FILING)
        self.assertEqual(self.adapter.adapter_name, "sec-filing")
        self.assertEqual(self.adapter.adapter_version, "1")
        envelope = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        self.assertEqual(envelope.source_id, "synthetic-sec")
        self.assertEqual(envelope.source_version_id, "synthetic-sec-policy-v1")
        self.assertEqual(envelope.adapter_name, "sec-filing")
        self.assertEqual(envelope.adapter_version, "1")
        self.assertEqual(envelope.language, "en")
        self.assertIsNone(envelope.last_updated_at)
        self.assertIsNone(envelope.parent_evidence_id)
        self.assertIsNone(envelope.lineage_relation)
        self.assertIs(envelope.evidence_status, EvidenceStatus.REPORTED)
        self.assertEqual(
            envelope.document_family_id,
            "sec:synthetic-sec:0000001234:0000009999-26-000001:synthetic-10k.htm",
        )
        self.assertEqual(envelope.evidence_id, f"{envelope.document_family_id}:v1")
        self.assertEqual(
            envelope.provider_record_id,
            "sec:0000001234:0000009999-26-000001:synthetic-10k.htm",
        )
        # The accession prefix belongs to a synthetic filing agent, so it need
        # not match the issuer CIK used in the EDGAR archive path.
        self.assertEqual(
            envelope.canonical_url,
            "https://www.sec.gov/Archives/edgar/data/1234/"
            "000000999926000001/synthetic-10k.htm",
        )
        expected_metadata = {
            "sec": {
                "cik": "0000001234",
                "accession_number": ACCESSION,
                "primary_document": PRIMARY_DOCUMENT,
                "form": "10-K",
                "document_version": 1,
                "root_accession_number": ACCESSION,
                "root_primary_document": PRIMARY_DOCUMENT,
                "filing_date": None,
                "acceptance_datetime": None,
            },
            "provider_metadata_json": "{}",
        }
        self.assertEqual(
            envelope.metadata_json,
            json.dumps(
                expected_metadata, sort_keys=True, separators=(",", ":"),
                ensure_ascii=False,
            ),
        )

    def test_equivalent_normalized_inputs_produce_identical_envelopes(self) -> None:
        expected = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        offset = timezone(timedelta(hours=5, minutes=30))
        for cik in (1234, "1234", "0000001234"):
            metadata = {
                **make_metadata(),
                "cik": cik,
                "accession_number": "000000999926000001",
                "evidence_status": "reported",
                "requested_uses": ("internal_research", SourceUse.RAW_STORAGE),
                "first_published_at": timestamp(2, 9).astimezone(offset).isoformat(),
                "retrieved_at": "2026-01-02T11:00:00Z",
                "available_to_model_at": timestamp(2).astimezone(offset),
                "root_accession_number": "000000999926000001",
                "root_primary_document": PRIMARY_DOCUMENT,
                "document_version": 1,
            }
            with self.subTest(cik=cik):
                envelope = self.adapter.to_envelope(RAW_CONTENT, metadata=metadata)
                self.assertEqual(envelope, expected)
                self.assertEqual(
                    immutable_record_hash(envelope), immutable_record_hash(expected)
                )

    def test_content_and_input_mapping_are_preserved_without_io_or_hashing(
        self,
    ) -> None:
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
        self.assertEqual(
            envelope.raw_content.encode("utf-8"), RAW_CONTENT.encode("utf-8")
        )
        self.assertEqual(
            json.loads(envelope.metadata_json)["provider_metadata_json"],
            metadata["metadata_json"],
        )

    def test_source_id_is_escaped_as_one_identifier_component(self) -> None:
        metadata = {**make_metadata(), "source_id": "synthetic sec/a:b"}
        envelope = self.adapter.to_envelope(RAW_CONTENT, metadata=metadata)
        self.assertTrue(
            envelope.evidence_id.startswith("sec:synthetic%20sec%2Fa%3Ab:")
        )
        self.assertTrue(
            envelope.document_family_id.startswith("sec:synthetic%20sec%2Fa%3Ab:")
        )
        escaped_literal = self.adapter.to_envelope(
            RAW_CONTENT,
            metadata={**metadata, "source_id": "synthetic%20sec%2Fa%3Ab"},
        )
        self.assertNotEqual(escaped_literal.evidence_id, envelope.evidence_id)
        self.assertEqual(
            escaped_literal.provider_record_id, envelope.provider_record_id
        )
        self.assertEqual(escaped_literal.canonical_url, envelope.canonical_url)

    def test_document_identity_does_not_depend_on_mutable_observation_metadata(
        self,
    ) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        changed = self.adapter.to_envelope(
            "Synthetic changed content",
            metadata={
                **make_metadata(),
                "source_version_id": "synthetic-new-policy",
                "title": "Changed title",
                "evidence_status": "confirmed",
                "retrieved_at": timestamp(4, 11),
                "available_to_model_at": timestamp(4),
            },
        )
        self.assertEqual(changed.evidence_id, original.evidence_id)
        self.assertEqual(changed.document_family_id, original.document_family_id)
        self.assertEqual(changed.provider_record_id, original.provider_record_id)

    def test_required_metadata_fields_cannot_be_omitted(self) -> None:
        for field in make_metadata():
            metadata = make_metadata()
            del metadata[field]
            with self.subTest(field=field):
                with self.assertRaisesRegex(ValueError, field):
                    self.adapter.to_envelope(RAW_CONTENT, metadata=metadata)

    def test_metadata_requires_mapping_and_rejects_unknown_override_fields(
        self,
    ) -> None:
        for value in (None, [], "{}", 1):
            with self.subTest(metadata=value):
                with self.assertRaises(ValueError):
                    self.adapter.to_envelope(RAW_CONTENT, metadata=value)
        for field in (
            "canonical_url", "evidence_id", "document_family_id", "provider_record_id",
            "source_name", "source_tier", "source_type", "allowed_uses",
            "adapter_name", "adapter_version", "unexpected", 123,
        ):
            with self.subTest(field=field):
                with self.assertRaises(ValueError):
                    self.adapter.to_envelope(
                        RAW_CONTENT, metadata={**make_metadata(), field: "injected"}
                    )

    def test_required_text_and_optional_language_require_nonblank_strings(self) -> None:
        for field in ("source_id", "source_version_id", "title", "language"):
            for value in (None, "", " \t\n", 123, True):
                with self.subTest(field=field, value=value):
                    with self.assertRaisesRegex(ValueError, field):
                        self.adapter.to_envelope(
                            RAW_CONTENT, metadata={**make_metadata(), field: value}
                        )

    def test_cik_requires_positive_ascii_integer_with_at_most_ten_digits(self) -> None:
        for value in (
            0, -1, 10000000000, True, False, 1234.0, None, "", "0",
            "0000000000", "00000001234", "12345678901", "+1234", " 1234",
            "1234 ", "1.0", "１２３４", "١٢٣٤",
        ):
            with self.subTest(cik=value):
                with self.assertRaisesRegex(ValueError, "cik"):
                    self.adapter.to_envelope(
                        RAW_CONTENT, metadata={**make_metadata(), "cik": value}
                    )
        largest = self.adapter.to_envelope(
            RAW_CONTENT, metadata={**make_metadata(), "cik": 9999999999}
        )
        self.assertIn("/9999999999/", largest.canonical_url)

    def test_accession_formats_are_validated_for_current_and_root_ids(self) -> None:
        for field in ("accession_number", "root_accession_number"):
            for value in (
                None, 999926000001, "", "0000009999-2026-000001",
                "0000009999-26-00001", "0000009999260000010",
                "0000009999/26/000001", "0000009999-26-000001 ",
                "００００００９９９９-２６-０００００１",
            ):
                metadata = {
                    **make_metadata(),
                    "root_accession_number": ACCESSION,
                    "root_primary_document": PRIMARY_DOCUMENT,
                    field: value,
                }
                with self.subTest(field=field, value=value):
                    with self.assertRaisesRegex(ValueError, field):
                        self.adapter.to_envelope(RAW_CONTENT, metadata=metadata)

    def test_primary_document_rejects_paths_and_url_syntax(self) -> None:
        for field in ("primary_document", "root_primary_document"):
            for value in (
                None, 123, "", ".", "..", "../filing.htm", "/filing.htm",
                "dir/filing.htm", "dir\\filing.htm", "filing..htm",
                "filing%2Ehtm", "filing.htm?download=1", "filing.htm#part",
                "filing name.htm", "filing:htm", "半導体.htm", "_filing.htm",
            ):
                metadata = {
                    **make_metadata(),
                    "root_accession_number": ACCESSION,
                    "root_primary_document": PRIMARY_DOCUMENT,
                    field: value,
                }
                with self.subTest(field=field, value=value):
                    with self.assertRaisesRegex(ValueError, field):
                        self.adapter.to_envelope(RAW_CONTENT, metadata=metadata)
        valid = self.adapter.to_envelope(
            RAW_CONTENT,
            metadata={**make_metadata(), "primary_document": "A1_filing-10K.htm"},
        )
        self.assertTrue(valid.canonical_url.endswith("/A1_filing-10K.htm"))

    def test_only_supported_exact_form_names_are_accepted(self) -> None:
        parent = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        for form in ("10-K", "10-Q", "8-K", "10-K/A", "10-Q/A", "8-K/A"):
            metadata = (
                amendment_metadata(parent) if form.endswith("/A") else make_metadata()
            )
            with self.subTest(form=form):
                envelope = self.adapter.to_envelope(
                    RAW_CONTENT, metadata={**metadata, "form": form}
                )
                self.assertEqual(
                    json.loads(envelope.metadata_json)["sec"]["form"], form
                )
        for form in (None, 10, "", "10-k", "10-K ", " 10-K", "10-KA", "20-F", "S-1"):
            with self.subTest(form=form):
                with self.assertRaisesRegex(ValueError, "form"):
                    self.adapter.to_envelope(
                        RAW_CONTENT, metadata={**make_metadata(), "form": form}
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
                        RAW_CONTENT,
                        metadata={**make_metadata(), "requested_uses": uses},
                    )

    def test_explicit_status_is_validated_without_inference_from_form(self) -> None:
        for status in (None, "", "CONFIRMED", "unknown", SourceTier.PRIMARY):
            with self.subTest(status=status):
                with self.assertRaisesRegex(ValueError, "evidence_status"):
                    self.adapter.to_envelope(
                        RAW_CONTENT,
                        metadata={**make_metadata(), "evidence_status": status},
                    )
        for status in ("rumor", EvidenceStatus.REPORTED, EvidenceStatus.CONFIRMED):
            with self.subTest(status=status):
                envelope = self.adapter.to_envelope(
                    RAW_CONTENT, metadata={**make_metadata(), "evidence_status": status}
                )
                expected = status.value if isinstance(status, EvidenceStatus) else status
                self.assertEqual(envelope.evidence_status.value, expected)

    def test_all_timestamps_reject_naive_and_wrong_typed_values(self) -> None:
        for field in (
            "first_published_at", "last_updated_at", "retrieved_at",
            "available_to_model_at", "acceptance_datetime",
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

    def test_publication_update_retrieval_and_availability_order_is_enforced(
        self,
    ) -> None:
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

    def test_acceptance_and_filing_dates_are_separate_declared_metadata(self) -> None:
        metadata = {
            **make_metadata(),
            "filing_date": "2026-01-02",
            "acceptance_datetime": "2026-01-02T05:00:00-05:00",
            "last_updated_at": "2026-01-02T10:30:00Z",
            "language": "ja",
        }
        envelope = self.adapter.to_envelope(RAW_CONTENT, metadata=metadata)
        sec = json.loads(envelope.metadata_json)["sec"]
        self.assertEqual(sec["filing_date"], "2026-01-02")
        self.assertEqual(sec["acceptance_datetime"], "2026-01-02T10:00:00.000000+00:00")
        self.assertEqual(envelope.first_published_at, timestamp(2, 9))
        self.assertEqual(envelope.retrieved_at, timestamp(2, 11))
        self.assertEqual(envelope.available_to_model_at, timestamp(2))
        self.assertEqual(
            envelope.last_updated_at, timestamp(2, 10) + timedelta(minutes=30)
        )
        self.assertEqual(envelope.language, "ja")
        equal = self.adapter.to_envelope(
            RAW_CONTENT,
            metadata={**metadata, "acceptance_datetime": timestamp(2, 11)},
        )
        self.assertEqual(
            json.loads(equal.metadata_json)["sec"]["acceptance_datetime"],
            "2026-01-02T11:00:00.000000+00:00",
        )
        with self.assertRaisesRegex(ValueError, "acceptance_datetime"):
            self.adapter.to_envelope(
                RAW_CONTENT,
                metadata={
                    **metadata,
                    "acceptance_datetime": timestamp(2, 11) + timedelta(microseconds=1),
                },
            )

    def test_filing_date_requires_valid_calendar_date_text(self) -> None:
        for value in (
            "2026-02-29", "2026-13-01", "2026-01-32", "20260102",
            "2026-1-2", "2026-01-02T00:00:00Z", date(2026, 1, 2), 20260102,
        ):
            with self.subTest(filing_date=value):
                with self.assertRaisesRegex(ValueError, "filing_date"):
                    self.adapter.to_envelope(
                        RAW_CONTENT, metadata={**make_metadata(), "filing_date": value}
                    )

    def test_optional_none_values_preserve_default_envelope(self) -> None:
        expected = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        actual = self.adapter.to_envelope(
            RAW_CONTENT,
            metadata={
                **make_metadata(),
                "last_updated_at": None,
                "filing_date": None,
                "acceptance_datetime": None,
                "parent_evidence_id": None,
                "lineage_relation": None,
            },
        )
        self.assertEqual(actual, expected)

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
            "acceptance_datetime": first_pass,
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
        with self.assertRaisesRegex(ValueError, "acceptance_datetime"):
            self.adapter.to_envelope(
                RAW_CONTENT,
                metadata={
                    **metadata,
                    "retrieved_at": first_pass,
                    "acceptance_datetime": second_pass,
                },
            )

    def test_provider_metadata_json_is_validated_and_preserved_as_text(self) -> None:
        for value in (
            None, {}, [], "[]", "null", "{", '{"bad": NaN}', '{"bad": Infinity}',
        ):
            with self.subTest(metadata_json=value):
                with self.assertRaisesRegex(ValueError, "metadata_json"):
                    self.adapter.to_envelope(
                        RAW_CONTENT,
                        metadata={**make_metadata(), "metadata_json": value},
                    )
        provider_json = '{ "source_tier": "social", "sec": {"cik": "injected"} }'
        envelope = self.adapter.to_envelope(
            RAW_CONTENT, metadata={**make_metadata(), "metadata_json": provider_json}
        )
        generated = json.loads(envelope.metadata_json)
        self.assertEqual(generated["provider_metadata_json"], provider_json)
        self.assertEqual(generated["sec"]["cik"], "0000001234")
        self.assertEqual(envelope.source_id, "synthetic-sec")

    def test_raw_content_requires_nonblank_utf8_encodable_text(self) -> None:
        for content in (None, b"synthetic bytes", b"\xff", "", " \n\t", "bad \ud800"):
            with self.subTest(content=repr(content)):
                with self.assertRaisesRegex(ValueError, "raw_content"):
                    self.adapter.to_envelope(content, metadata=make_metadata())

    def test_amendment_requires_explicit_original_root_and_parent_lineage(self) -> None:
        parent = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        complete = amendment_metadata(parent)
        for field in (
            "root_accession_number", "root_primary_document", "parent_evidence_id",
            "lineage_relation",
        ):
            metadata = dict(complete)
            del metadata[field]
            with self.subTest(missing=field):
                with self.assertRaises(ValueError):
                    self.adapter.to_envelope(RAW_CONTENT, metadata=metadata)
        with self.assertRaises(ValueError):
            self.adapter.to_envelope(
                RAW_CONTENT,
                metadata={**complete, "root_accession_number": AMENDMENT_ACCESSION},
            )
        amendment = self.adapter.to_envelope(
            "Synthetic amended filing", metadata=complete
        )
        self.assertEqual(amendment.document_family_id, parent.document_family_id)
        self.assertNotEqual(amendment.evidence_id, parent.evidence_id)
        self.assertEqual(amendment.parent_evidence_id, parent.evidence_id)
        self.assertIs(amendment.lineage_relation, LineageRelation.CORRECTION)
        self.assertIs(amendment.evidence_status, EvidenceStatus.REPORTED)
        self.assertIn(AMENDMENT_ACCESSION, amendment.evidence_id)
        self.assertTrue(amendment.canonical_url.endswith("/synthetic-10k_a.htm"))

    def test_nonamended_root_fields_must_match_current_document(self) -> None:
        for changes in (
            {"root_accession_number": ACCESSION},
            {"root_primary_document": PRIMARY_DOCUMENT},
            {
                "root_accession_number": AMENDMENT_ACCESSION,
                "root_primary_document": PRIMARY_DOCUMENT,
            },
            {
                "root_accession_number": ACCESSION,
                "root_primary_document": "another-document.htm",
            },
        ):
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError):
                    self.adapter.to_envelope(
                        RAW_CONTENT, metadata={**make_metadata(), **changes}
                    )

    def test_document_version_and_parent_requirements_are_explicit(self) -> None:
        parent = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        for version in (None, 0, -1, True, False, 2.0, "2"):
            with self.subTest(version=version):
                with self.assertRaisesRegex(ValueError, "document_version"):
                    self.adapter.to_envelope(
                        RAW_CONTENT,
                        metadata={**make_metadata(), "document_version": version},
                    )
        for changes in (
            {"document_version": 2},
            {
                "parent_evidence_id": parent.evidence_id,
                "lineage_relation": "update",
            },
        ):
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError):
                    self.adapter.to_envelope(
                        RAW_CONTENT, metadata={**make_metadata(), **changes}
                    )
        second = self.adapter.to_envelope(
            "Synthetic observed revision",
            metadata={
                **make_metadata(),
                "document_version": 2,
                "parent_evidence_id": parent.evidence_id,
                "lineage_relation": "update",
            },
        )
        self.assertEqual(second.evidence_id, parent.evidence_id[:-1] + "2")
        self.assertEqual(second.document_family_id, parent.document_family_id)
        self.assertEqual(second.provider_record_id, parent.provider_record_id)

    def test_lineage_relations_are_not_inferred_from_amendment_form(self) -> None:
        parent = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        for relation in LineageRelation:
            status = (
                EvidenceStatus.DENIED
                if relation is LineageRelation.DENIAL else EvidenceStatus.REPORTED
            )
            metadata = {
                **amendment_metadata(parent),
                "lineage_relation": relation.value,
                "evidence_status": status,
            }
            with self.subTest(relation=relation):
                envelope = self.adapter.to_envelope(RAW_CONTENT, metadata=metadata)
                self.assertIs(envelope.lineage_relation, relation)
                self.assertIs(envelope.evidence_status, status)
        for changes in (
            {"lineage_relation": "unknown"},
            {"lineage_relation": "denial", "evidence_status": "reported"},
            {"lineage_relation": "correction", "evidence_status": "denied"},
        ):
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError):
                    self.adapter.to_envelope(
                        RAW_CONTENT, metadata={**amendment_metadata(parent), **changes}
                    )


class SECFilingAdapterIngestionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "synthetic-sec.sqlite3"
        self.repo = SQLiteResearchRepository(self.db_path)
        self.source = make_source()
        self.repo.append_source_definition(self.source)
        self.service = IngestionService(self.repo)
        self.adapter = SECFilingAdapter()

    def tearDown(self) -> None:
        self.repo.close()
        self.temp_dir.cleanup()

    def test_original_and_amendment_round_trip_with_separate_availability(self) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        amendment = self.adapter.to_envelope(
            "Synthetic amended filing content",
            metadata=amendment_metadata(original),
        )
        for envelope in (original, amendment):
            self.assertTrue(self.service.ingest(envelope).inserted)
            self.assertFalse(self.service.ingest(envelope).inserted)
        self.repo.close()
        self.repo = SQLiteResearchRepository(self.db_path)
        self.assertEqual(self.repo.schema_version, self.repo.latest_supported_schema_version)
        self.assertEqual(
            self.repo.get_source_version(self.source.source_version_id), self.source
        )
        for envelope in (original, amendment):
            self.assertEqual(
                self.repo.get_ingestion_envelope(envelope.evidence_id), envelope
            )
            evidence = self.repo.get_evidence(envelope.evidence_id)
            self.assertEqual(evidence.raw_content, envelope.raw_content)
            self.assertEqual(evidence.source_tier, SourceTier.PRIMARY)
            self.assertEqual(evidence.source_name, self.source.source_name)
            self.assertEqual(evidence.parent_evidence_id, envelope.parent_evidence_id)
            self.assertEqual(evidence.first_published_at, envelope.first_published_at)
            self.assertEqual(
                evidence.available_to_model_at, envelope.available_to_model_at
            )
        self.assertIsNone(
            self.repo.get_ingestion_envelope(
                amendment.evidence_id,
                as_of=amendment.available_to_model_at - timedelta(microseconds=1),
            )
        )
        self.assertEqual(
            self.repo.get_ingestion_envelope(
                amendment.evidence_id, as_of=amendment.available_to_model_at
            ),
            amendment,
        )
        self.assertEqual(len(self.repo.list_evidence()), 2)

    def test_normalized_duplicate_retries_and_observation_version_two(self) -> None:
        metadata = make_metadata()
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=metadata)
        self.service.ingest(original)
        normalized = self.adapter.to_envelope(
            RAW_CONTENT,
            metadata={
                **metadata,
                "cik": "0000001234",
                "accession_number": "000000999926000001",
                "evidence_status": "reported",
                "requested_uses": ("internal_research", "raw_storage"),
            },
        )
        self.assertFalse(self.service.ingest(normalized).inserted)
        changed_content = self.adapter.to_envelope(
            "Synthetic changed content", metadata=metadata
        )
        with self.assertRaises(ImmutableRecordConflict):
            self.service.ingest(changed_content)
        changed_title = self.adapter.to_envelope(
            RAW_CONTENT, metadata={**metadata, "title": "Changed title"}
        )
        with self.assertRaises(ImmutableRecordConflict):
            self.service.ingest(changed_title)
        revision = self.adapter.to_envelope(
            "Synthetic changed content",
            metadata={
                **metadata,
                "document_version": 2,
                "parent_evidence_id": original.evidence_id,
                "lineage_relation": "update",
                "last_updated_at": timestamp(3, 8),
                "retrieved_at": timestamp(3, 10),
                "available_to_model_at": timestamp(3, 11),
            },
        )
        self.assertTrue(self.service.ingest(revision).inserted)
        self.assertEqual(revision.document_family_id, original.document_family_id)
        self.assertEqual(revision.provider_record_id, original.provider_record_id)
        self.assertEqual(len(self.repo.list_evidence()), 2)
        self.assertEqual(
            self.repo.get_evidence(original.evidence_id).raw_content, RAW_CONTENT
        )

    def test_ingestion_rejects_backdated_amendment_observations(self) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        self.service.ingest(original)
        for retrieved, available in (
            (timestamp(2, 10), timestamp(2)),
            (timestamp(2, 11), timestamp(2, 11) + timedelta(minutes=30)),
        ):
            with self.subTest(retrieved=retrieved, available=available):
                amendment = self.adapter.to_envelope(
                    "Synthetic backdated amendment",
                    metadata={
                        **amendment_metadata(original),
                        "first_published_at": timestamp(2, 9),
                        "retrieved_at": retrieved,
                        "available_to_model_at": available,
                    },
                )
                with self.assertRaises(PointInTimeIntegrityError):
                    self.service.ingest(amendment)
        self.assertEqual(len(self.repo.list_evidence()), 1)

    def test_persisted_parent_must_match_adapter_family_and_source(self) -> None:
        original = self.adapter.to_envelope(RAW_CONTENT, metadata=make_metadata())
        self.service.ingest(original)
        other = make_source("synthetic-other-sec")
        self.repo.append_source_definition(other)
        for changes in (
            {"parent_evidence_id": "missing-parent"},
            {"root_accession_number": "0000009999-26-000099"},
            {
                "source_id": other.source_id,
                "source_version_id": other.source_version_id,
            },
        ):
            with self.subTest(changes=changes):
                amendment = self.adapter.to_envelope(
                    "Synthetic wrong lineage",
                    metadata={**amendment_metadata(original), **changes},
                )
                with self.assertRaises(ReferentialIntegrityError):
                    self.service.ingest(amendment)
        self.assertEqual(len(self.repo.list_evidence()), 1)

    def test_sec_category_and_public_domain_label_do_not_grant_storage(self) -> None:
        denied_source = replace(
            make_source("synthetic-denied-sec"),
            license_class=LicenseClass.PUBLIC_DOMAIN,
            allowed_uses=(SourceUse.INTERNAL_RESEARCH,),
        )
        self.repo.append_source_definition(denied_source)
        envelope = self.adapter.to_envelope(
            RAW_CONTENT,
            metadata={
                **make_metadata(),
                "source_id": denied_source.source_id,
                "source_version_id": denied_source.source_version_id,
            },
        )
        with self.assertRaises(IngestionPolicyError):
            self.service.ingest(envelope)
        self.assertEqual(self.repo.list_evidence(), ())
        self.assertIsNone(self.repo.get_ingestion_envelope(envelope.evidence_id))


if __name__ == "__main__":
    unittest.main()
