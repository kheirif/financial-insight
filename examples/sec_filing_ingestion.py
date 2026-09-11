"""Synthetic primary filing and amendment through the offline SEC adapter."""

from datetime import datetime, timezone

from causal_investment_engine import (
    IngestionService,
    LicenseClass,
    SECFilingAdapter,
    SECIngestionAdapter,
    SourceDefinition,
    SourceTier,
    SourceType,
    SourceUse,
    SQLiteResearchRepository,
)


def main() -> None:
    policy_time = datetime(2026, 1, 1, tzinfo=timezone.utc)
    policy = SourceDefinition(
        source_id="synthetic-sec",
        source_version_id="synthetic-sec-policy-v1",
        source_name="Synthetic SEC filing fixtures",
        source_tier=SourceTier.PRIMARY,
        source_type=SourceType.SEC_FILING,
        is_primary=True,
        license_class=LicenseClass.SYNTHETIC,
        allowed_uses=(SourceUse.RAW_STORAGE, SourceUse.INTERNAL_RESEARCH),
        license_reference="synthetic-sec-policy-v1",
        redistribution_constraints="Synthetic fixture; redistribution not requested.",
        cadence="event_driven",
        active_from=policy_time,
        retrieved_at=policy_time,
        available_to_model_at=policy_time,
        enabled=True,
        provider="synthetic-sec-fixtures",
    )
    adapter: SECIngestionAdapter = SECFilingAdapter()
    original_metadata: dict[str, object] = {
        "source_id": policy.source_id,
        "source_version_id": policy.source_version_id,
        "cik": "9999000001",
        "accession_number": "9999000002-26-000001",
        "primary_document": "synthetic-annual.htm",
        "form": "10-K",
        "title": "Synthetic annual capacity disclosure",
        "evidence_status": "reported",
        "first_published_at": "2026-01-02T10:01:00+00:00",
        "retrieved_at": "2026-01-02T10:02:00+00:00",
        "available_to_model_at": "2026-01-02T10:03:00+00:00",
        "filing_date": "2026-01-02",
        "acceptance_datetime": "2026-01-02T10:00:00+00:00",
        "requested_uses": ["raw_storage", "internal_research"],
        "metadata_json": '{"fixture":"synthetic; no actual SEC filing"}',
    }
    original_content = "<html><body>Synthetic capacity: 100 units.</body></html>\r\n"
    original = adapter.to_envelope(original_content, metadata=original_metadata)

    with SQLiteResearchRepository() as repository:
        repository.append_source_definition(policy)
        service = IngestionService(repository)
        first = service.ingest(original)
        assert first.inserted
        assert not service.ingest(adapter.to_envelope(
            original_content, metadata=original_metadata
        )).inserted
        amendment_metadata = {
            **original_metadata,
            "accession_number": "9999000002-26-000002",
            "primary_document": "synthetic-amendment.htm",
            "form": "10-K/A",
            "title": "Synthetic amendment of capacity disclosure",
            "first_published_at": "2026-01-05T10:01:00+00:00",
            "retrieved_at": "2026-01-05T10:02:00+00:00",
            "available_to_model_at": "2026-01-05T10:03:00+00:00",
            "filing_date": "2026-01-05",
            "acceptance_datetime": "2026-01-05T10:00:00+00:00",
            "root_accession_number": original_metadata["accession_number"],
            "root_primary_document": original_metadata["primary_document"],
            "parent_evidence_id": first.record_id,
            "lineage_relation": "correction",
        }
        amendment_content = "<html><body>Synthetic correction: 90 units.</body></html>\r\n"
        amendment = adapter.to_envelope(amendment_content, metadata=amendment_metadata)
        second = service.ingest(amendment)
        assert second.inserted
        assert original.document_family_id == amendment.document_family_id
        assert repository.get_ingestion_envelope(second.record_id) == amendment
        assert repository.get_evidence(first.record_id).raw_content == original_content
        assert repository.get_evidence(second.record_id).raw_content == amendment_content
        assert repository.get_evidence(
            second.record_id, as_of=original.available_to_model_at
        ) is None
        assert len(repository.list_evidence(
            document_family_id=original.document_family_id,
            as_of=amendment.available_to_model_at,
        )) == 2
    print("SEC adapter example passed: original, exact retry, and linked amendment preserved.")


if __name__ == "__main__":
    main()
