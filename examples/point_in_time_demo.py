from datetime import datetime, timedelta, timezone

from financial_insight import (
    ClaimStatus,
    EvidenceKind,
    EvidenceRecord,
    EvidenceRelationRecord,
    RelationType,
    SQLiteRepository,
)


def main() -> None:
    base = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
    original = EvidenceRecord.from_content(
        evidence_id="article-v1",
        source_uri="https://example.test/article",
        source_name="Example Wire",
        title="Prototype reported",
        body="A source reports that a prototype is operational.",
        kind=EvidenceKind.NEWS,
        claim_status=ClaimStatus.REPORTED,
        first_published_at=base,
        last_updated_at=base,
        retrieved_at=base + timedelta(minutes=2),
        available_to_model_at=base + timedelta(minutes=3),
    )
    correction = EvidenceRecord.from_content(
        evidence_id="article-v2",
        source_uri="https://example.test/article",
        source_name="Example Wire",
        title="Prototype report corrected",
        body="The prototype generated a component but did not complete the end product.",
        kind=EvidenceKind.NEWS,
        claim_status=ClaimStatus.CORROBORATED,
        first_published_at=base,
        last_updated_at=base + timedelta(hours=2),
        retrieved_at=base + timedelta(hours=2, minutes=1),
        available_to_model_at=base + timedelta(hours=2, minutes=2),
        parent_evidence_id=original.evidence_id,
    )
    relation = EvidenceRelationRecord(
        relation_id="correction-v2-v1",
        from_evidence_id=correction.evidence_id,
        to_evidence_id=original.evidence_id,
        relation_type=RelationType.CORRECTS,
        created_at=correction.retrieved_at,
        available_to_model_at=correction.available_to_model_at,
    )

    with SQLiteRepository() as repository:
        repository.append_evidence(original)
        repository.append_evidence(correction)
        repository.append_relation(relation)

        before = repository.list_evidence_as_of(base + timedelta(hours=1))
        after = repository.list_evidence_as_of(base + timedelta(hours=3))

    print("Visible after one hour:", [item.evidence_id for item in before])
    print("Visible after three hours:", [item.evidence_id for item in after])


if __name__ == "__main__":
    main()
