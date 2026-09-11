from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from datetime import datetime, timezone
from typing import Literal, cast
import unittest

from causal_investment_engine.adapters import (
    CompanyIRIngestionAdapter,
    IngestionAdapter,
    NewsProviderIngestionAdapter,
    RegulatorIngestionAdapter,
    SECIngestionAdapter,
)
from causal_investment_engine.contracts import (
    EvidenceStatus,
    IngestionEnvelope,
    LineageRelation,
    SourceType,
    SourceUse,
)
from causal_investment_engine.repository.serialization import immutable_record_hash


class SyntheticCompanyIRAdapter:
    """Test-only normalizer for explicitly supplied synthetic metadata.

    Timestamp values are ISO 8601 strings; status, lineage, and requested uses
    use the public enum values. No provider integration is represented here.
    """

    @property
    def source_type(self) -> Literal[SourceType.COMPANY_IR]:
        return SourceType.COMPANY_IR

    @property
    def adapter_name(self) -> str:
        return "synthetic-company-ir"

    @property
    def adapter_version(self) -> str:
        return "1"

    def to_envelope(
        self, raw_content: str, *, metadata: Mapping[str, object]
    ) -> IngestionEnvelope:
        def timestamp(name: str) -> datetime:
            return datetime.fromisoformat(cast(str, metadata[name]))

        relation = metadata.get("lineage_relation")
        return IngestionEnvelope(
            evidence_id=cast(str, metadata["evidence_id"]),
            source_id=cast(str, metadata["source_id"]),
            source_version_id=cast(str, metadata["source_version_id"]),
            document_family_id=cast(str, metadata["document_family_id"]),
            evidence_status=EvidenceStatus(metadata["evidence_status"]),
            title=cast(str, metadata["title"]),
            raw_content=raw_content,
            first_published_at=timestamp("first_published_at"),
            last_updated_at=(
                timestamp("last_updated_at")
                if metadata.get("last_updated_at") is not None else None
            ),
            retrieved_at=timestamp("retrieved_at"),
            available_to_model_at=timestamp("available_to_model_at"),
            adapter_name=self.adapter_name,
            adapter_version=self.adapter_version,
            requested_uses=tuple(
                SourceUse(value)
                for value in cast(tuple[str, ...], metadata["requested_uses"])
            ),
            canonical_url=cast(str | None, metadata.get("canonical_url")),
            provider_record_id=cast(str | None, metadata.get("provider_record_id")),
            parent_evidence_id=cast(str | None, metadata.get("parent_evidence_id")),
            lineage_relation=None if relation is None else LineageRelation(relation),
            language=cast(str, metadata.get("language", "en")),
            metadata_json=cast(str, metadata.get("metadata_json", "{}")),
        )


def synthetic_metadata() -> dict[str, object]:
    return {
        "evidence_id": "synthetic-release-1-v1",
        "source_id": "synthetic-company-ir",
        "source_version_id": "synthetic-policy-v1",
        "document_family_id": "synthetic-company-ir:release-1",
        "evidence_status": "reported",
        "title": "Synthetic capacity release",
        "first_published_at": "2026-01-01T12:00:00+00:00",
        "last_updated_at": "2026-01-01T07:01:00-05:00",
        "retrieved_at": "2026-01-01T07:02:00-05:00",
        "available_to_model_at": "2026-01-01T12:03:00+00:00",
        "requested_uses": ("raw_storage", "internal_research"),
        "canonical_url": "https://example.test/releases/1",
        "provider_record_id": "synthetic-provider-record-1",
        "language": "en",
        "metadata_json": '{"fixture": "synthetic", "revision": 1}',
    }


class IngestionAdapterTests(unittest.TestCase):
    def test_offline_adapter_structurally_implements_the_interface(self) -> None:
        adapter: CompanyIRIngestionAdapter = SyntheticCompanyIRAdapter()
        self.assertIsInstance(adapter, IngestionAdapter)
        self.assertNotIsInstance(object(), IngestionAdapter)
        self.assertIs(adapter.source_type, SourceType.COMPANY_IR)

    def test_category_interfaces_are_not_concrete_connectors(self) -> None:
        for interface in (
            IngestionAdapter, SECIngestionAdapter, CompanyIRIngestionAdapter,
            RegulatorIngestionAdapter, NewsProviderIngestionAdapter,
        ):
            with self.subTest(interface=interface.__name__):
                with self.assertRaises(TypeError):
                    interface()

    def test_normalization_is_deterministic_and_preserves_audit_inputs(self) -> None:
        adapter: IngestionAdapter = SyntheticCompanyIRAdapter()
        metadata = synthetic_metadata()
        original_metadata = deepcopy(metadata)
        raw_content = "Synthetic capacity: 10 units.\r\nUnicode example: café.\n"
        envelope = adapter.to_envelope(raw_content, metadata=metadata)
        replay = adapter.to_envelope(raw_content, metadata=metadata)

        self.assertEqual(envelope, replay)
        self.assertEqual(immutable_record_hash(envelope), immutable_record_hash(replay))
        self.assertEqual(metadata, original_metadata)
        self.assertEqual(envelope.raw_content, raw_content)
        for field in (
            "evidence_id", "source_id", "source_version_id", "document_family_id",
            "title", "canonical_url", "provider_record_id", "metadata_json",
        ):
            self.assertEqual(getattr(envelope, field), metadata[field])
        self.assertEqual(envelope.adapter_name, adapter.adapter_name)
        self.assertEqual(envelope.adapter_version, adapter.adapter_version)
        for field, minute in (
            ("first_published_at", 0), ("last_updated_at", 1),
            ("retrieved_at", 2), ("available_to_model_at", 3),
        ):
            self.assertEqual(
                getattr(envelope, field),
                datetime(2026, 1, 1, 12, minute, tzinfo=timezone.utc),
            )

    def test_revision_preserves_family_and_explicit_lineage(self) -> None:
        adapter: IngestionAdapter = SyntheticCompanyIRAdapter()
        metadata = synthetic_metadata()
        first = adapter.to_envelope("Synthetic first release.", metadata=metadata)
        revised_metadata = {
            **metadata,
            "evidence_id": "synthetic-release-1-v2",
            "last_updated_at": "2026-01-01T12:04:00+00:00",
            "retrieved_at": "2026-01-01T12:05:00+00:00",
            "available_to_model_at": "2026-01-01T12:06:00+00:00",
            "parent_evidence_id": first.evidence_id,
            "lineage_relation": "correction",
        }
        revised = adapter.to_envelope(
            "Synthetic corrected release.", metadata=revised_metadata
        )
        self.assertEqual(revised.document_family_id, first.document_family_id)
        self.assertEqual(revised.parent_evidence_id, first.evidence_id)
        self.assertIs(revised.lineage_relation, LineageRelation.CORRECTION)
        self.assertNotEqual(revised.raw_content, first.raw_content)

    def test_invalid_availability_cannot_be_hidden_by_the_adapter(self) -> None:
        metadata = {
            **synthetic_metadata(),
            "available_to_model_at": "2026-01-01T12:01:00+00:00",
        }
        with self.assertRaisesRegex(ValueError, "available_to_model_at"):
            SyntheticCompanyIRAdapter().to_envelope("Synthetic text.", metadata=metadata)


if __name__ == "__main__":
    unittest.main()
