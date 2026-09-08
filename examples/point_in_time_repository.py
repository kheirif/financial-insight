"""Small executable demonstration of point-in-time evidence visibility."""

from datetime import datetime, timedelta, timezone

from causal_investment_engine import (
    EvidenceRecord,
    EvidenceStatus,
    LineageRelation,
    SourceTier,
    SQLiteResearchRepository,
)


UTC = timezone.utc


def make_record(
    evidence_id: str,
    content: str,
    available_at: datetime,
    *,
    status: EvidenceStatus = EvidenceStatus.REPORTED,
    parent_evidence_id: str | None = None,
    relation: LineageRelation | None = None,
) -> EvidenceRecord:
    retrieved_at = available_at - timedelta(minutes=1)
    first_published_at = retrieved_at - timedelta(minutes=10)
    return EvidenceRecord(
        evidence_id=evidence_id,
        document_family_id="example-chip-story",
        source_name="Synthetic example source",
        source_tier=SourceTier.HIGH_TRUST_NEWS,
        evidence_status=status,
        title=evidence_id,
        raw_content=content,
        content_hash=EvidenceRecord.sha256(content),
        first_published_at=first_published_at,
        retrieved_at=retrieved_at,
        available_to_model_at=available_at,
        parent_evidence_id=parent_evidence_id,
        lineage_relation=relation,
    )


def main() -> None:
    report_time = datetime(2026, 9, 8, 16, 0, tzinfo=UTC)
    denial_time = report_time + timedelta(hours=4)
    report = make_record(
        "evidence-report",
        "A synthetic source reports a chip-manufacturing milestone.",
        report_time,
    )
    denial = make_record(
        "evidence-denial",
        "The synthetic company denies that the milestone was achieved.",
        denial_time,
        status=EvidenceStatus.DENIED,
        parent_evidence_id=report.evidence_id,
        relation=LineageRelation.DENIAL,
    )

    with SQLiteResearchRepository() as repository:
        repository.append_evidence(report)
        repository.append_evidence(denial)

        before_denial = repository.list_evidence(
            as_of=denial_time - timedelta(seconds=1)
        )
        after_denial = repository.list_evidence(as_of=denial_time)

    assert [item.evidence_id for item in before_denial] == ["evidence-report"]
    assert [item.evidence_id for item in after_denial] == [
        "evidence-report",
        "evidence-denial",
    ]
    print("Point-in-time example passed: future evidence remained hidden.")


if __name__ == "__main__":
    main()
