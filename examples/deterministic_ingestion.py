"""Offline ingestion using synthetic content and explicit source permissions."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone

from causal_investment_engine import (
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
    SQLiteResearchRepository,
)


def main() -> None:
    observed = datetime(2026, 1, 1, 9, tzinfo=timezone.utc)
    policy = SourceDefinition(
        source_id="synthetic-company-ir",
        source_version_id="synthetic-policy-v1",
        source_name="Synthetic Company IR",
        source_tier=SourceTier.PRIMARY,
        source_type=SourceType.COMPANY_IR,
        is_primary=True,
        license_class=LicenseClass.SYNTHETIC,
        allowed_uses=(SourceUse.RAW_STORAGE, SourceUse.INTERNAL_RESEARCH),
        license_reference="synthetic-fixture-policy-v1",
        redistribution_constraints="Redistribution is not permitted by this fixture.",
        cadence="event_driven",
        active_from=observed,
        retrieved_at=observed,
        available_to_model_at=observed,
        enabled=True,
        canonical_domain="example.test",
    )
    envelope = IngestionEnvelope(
        evidence_id="synthetic-release-v1",
        source_id=policy.source_id,
        source_version_id=policy.source_version_id,
        document_family_id="synthetic-company-ir:release-1",
        evidence_status=EvidenceStatus.REPORTED,
        title="Synthetic capacity release",
        raw_content="Synthetic company reports capacity of 10 illustrative units.\n",
        first_published_at=observed + timedelta(hours=1),
        retrieved_at=observed + timedelta(hours=1, minutes=1),
        available_to_model_at=observed + timedelta(hours=1, minutes=2),
        adapter_name="synthetic-fixture",
        adapter_version="1",
        requested_uses=(SourceUse.RAW_STORAGE, SourceUse.INTERNAL_RESEARCH),
        canonical_url="https://example.test/releases/1",
        metadata_json='{"fixture":"synthetic"}',
    )
    correction = replace(
        envelope,
        evidence_id="synthetic-release-v2",
        raw_content="Synthetic correction: capacity is 8 illustrative units.\n",
        last_updated_at=observed + timedelta(hours=2),
        retrieved_at=observed + timedelta(hours=2, minutes=1),
        available_to_model_at=observed + timedelta(hours=2, minutes=2),
        parent_evidence_id=envelope.evidence_id,
        lineage_relation=LineageRelation.CORRECTION,
    )
    disabled = replace(
        policy,
        source_version_id="synthetic-policy-v2",
        supersedes_source_version_id=policy.source_version_id,
        retrieved_at=observed + timedelta(hours=3),
        available_to_model_at=observed + timedelta(hours=3),
        enabled=False,
        allowed_uses=(),
    )
    with SQLiteResearchRepository() as repository:
        repository.append_source_definition(policy)
        service = IngestionService(repository)
        first = service.ingest(envelope)
        alias = replace(envelope, evidence_id="synthetic-duplicate-input")
        duplicate = service.ingest(alias)
        assert first.inserted
        assert duplicate.record_id == first.record_id
        assert duplicate.duplicate_of == first.record_id
        assert not duplicate.inserted
        assert repository.get_ingestion_envelope(alias.evidence_id) == alias

        service.ingest(correction)
        before_correction = repository.list_evidence(as_of=envelope.available_to_model_at)
        assert tuple(record.evidence_id for record in before_correction) == (first.record_id,)
        assert repository.get_ingestion_envelope(correction.evidence_id) == correction

        repository.append_source_definition(disabled)
        assert not service.ingest(envelope).inserted
        forbidden = replace(
            envelope,
            evidence_id="synthetic-forbidden-release",
            document_family_id="synthetic-company-ir:release-2",
            source_version_id=disabled.source_version_id,
            retrieved_at=disabled.retrieved_at,
            available_to_model_at=disabled.available_to_model_at,
        )
        try:
            service.ingest(forbidden)
        except IngestionPolicyError:
            pass
        else:
            raise AssertionError("disabled source unexpectedly ingested evidence")
        assert repository.get_evidence(forbidden.evidence_id) is None
        assert repository.get_ingestion_envelope(forbidden.evidence_id) is None
    print("Ingestion example passed: duplicates, correction history, and source policy checked.")


if __name__ == "__main__":
    main()
