"""Synthetic cross-source article families with point-in-time retractions."""

from datetime import datetime, timedelta, timezone

from causal_investment_engine import (
    ArticleFamilyService,
    ArticleRelationship,
    ArticleRelationshipRetraction,
    ArticleRelationType,
    EvidenceStatus,
    IngestionEnvelope,
    IngestionService,
    LicenseClass,
    SourceDefinition,
    SourceTier,
    SourceType,
    SourceUse,
    SQLiteResearchRepository,
)


def main() -> None:
    start = datetime(2026, 1, 1, 9, tzinfo=timezone.utc)

    def at(hour: int) -> datetime:
        return start + timedelta(hours=hour)

    with SQLiteResearchRepository() as repository:
        policies = {}
        for source_id in ("synthetic-origin", "synthetic-copy", "synthetic-news"):
            policy = SourceDefinition(
                source_id=source_id,
                source_version_id=f"{source_id}-policy-v1",
                source_name=source_id,
                source_tier=SourceTier.HIGH_TRUST_NEWS,
                source_type=SourceType.NEWS_PROVIDER,
                is_primary=False,
                license_class=LicenseClass.SYNTHETIC,
                allowed_uses=(SourceUse.RAW_STORAGE, SourceUse.INTERNAL_RESEARCH),
                license_reference=f"{source_id}-synthetic-terms",
                redistribution_constraints="Redistribution is not permitted by this fixture.",
                cadence="event_driven",
                active_from=start,
                retrieved_at=start,
                available_to_model_at=start,
                enabled=True,
                provider="synthetic-fixtures",
            )
            repository.append_source_definition(policy)
            policies[source_id] = policy

        ingestion = IngestionService(repository)

        def ingest(evidence_id: str, source_id: str, content: str, hour: int) -> str:
            envelope = IngestionEnvelope(
                evidence_id=evidence_id,
                source_id=source_id,
                source_version_id=policies[source_id].source_version_id,
                document_family_id=f"{source_id}:{evidence_id}",
                evidence_status=EvidenceStatus.REPORTED,
                title=evidence_id,
                raw_content=content,
                first_published_at=at(hour) - timedelta(minutes=2),
                retrieved_at=at(hour) - timedelta(minutes=1),
                available_to_model_at=at(hour),
                adapter_name="synthetic-fixture",
                adapter_version="1",
                requested_uses=(SourceUse.RAW_STORAGE, SourceUse.INTERNAL_RESEARCH),
                provider_record_id=evidence_id,
            )
            return ingestion.ingest(envelope).record_id

        content = "Synthetic report: illustrative capacity is 10 units.\n"
        origin = ingest("article-origin", "synthetic-origin", content, 1)
        copy = ingest("article-copy", "synthetic-copy", content, 2)
        syndicated = ingest(
            "article-syndicated", "synthetic-news",
            "Synthetic edited report: capacity reaches 10 illustrative units.\n", 3,
        )
        declaration = ingest(
            "attribution-note", "synthetic-news",
            "Synthetic attribution: article-syndicated derives from article-origin.", 4,
        )
        withdrawal = ingest(
            "attribution-withdrawal", "synthetic-news",
            "Synthetic correction: the earlier attribution was mistaken.", 8,
        )

        # Persisting later records does not make them visible at an earlier cutoff.
        before = repository.list_article_families(as_of=at(4))
        assert len(before) == 4
        assert all(len(family.evidence_ids) == 1 for family in before)

        clustering = ArticleFamilyService(repository)
        exact = clustering.record_exact_copies(
            (origin, copy), observed_at=at(5), available_to_model_at=at(6),
        )
        assert len(exact) == 1 and exact[0].inserted
        retry = clustering.record_exact_copies(
            (copy, origin), observed_at=at(5), available_to_model_at=at(6),
        )
        assert len(retry) == 1 and not retry[0].inserted
        assert retry[0].record_id == exact[0].record_id
        assert repository.list_article_families(as_of=at(4)) == before
        assert all(
            len(family.evidence_ids) == 1
            for family in repository.list_article_families(as_of=at(5))
        )

        declared = ArticleRelationship(
            relationship_id="synthetic-syndication-1",
            evidence_id=syndicated,
            related_evidence_id=origin,
            relation_type=ArticleRelationType.DECLARED_SYNDICATION,
            observed_at=at(6),
            available_to_model_at=at(7),
            method="explicit-provider-attribution",
            method_version="1",
            basis_evidence_id=declaration,
        )
        repository.append_article_relationship(declared)
        joined = repository.list_article_families(as_of=at(7))
        assert any(
            family.evidence_ids == tuple(sorted((origin, copy, syndicated)))
            for family in joined
        )

        repository.append_article_relationship_retraction(ArticleRelationshipRetraction(
            retraction_id="synthetic-attribution-retraction-1",
            relationship_id=declared.relationship_id,
            observed_at=at(8),
            available_to_model_at=at(9),
            reason="The provider withdrew its attribution in a separate record.",
            method="explicit-provider-attribution-review",
            method_version="1",
            basis_evidence_id=withdrawal,
        ))
        assert repository.list_article_families(as_of=at(7)) == joined
        after = repository.list_article_families(as_of=at(9))
        assert any(family.evidence_ids == tuple(sorted((origin, copy))) for family in after)
        assert any(family.evidence_ids == (syndicated,) for family in after)
        assert repository.get_article_relationship(declared.relationship_id) == declared
        assert len(repository.list_article_relationships(as_of=at(9), active_only=True)) == 1
        assert repository.get_evidence(origin).raw_content == content
        assert repository.get_ingestion_envelope(copy).source_id == "synthetic-copy"

    print("Article-family example passed: exact copies, declared syndication, and historical retraction.")


if __name__ == "__main__":
    main()
