from datetime import datetime, timedelta, timezone

from causal_investment_engine import EvidenceRecord, EvidenceStatus, SQLiteRepository


base = datetime(2026, 1, 2, 14, 0, tzinfo=timezone.utc)

early = EvidenceRecord(
    source_uri="https://example.test/report",
    title="Prototype reported",
    body="A prototype was reported, but commercial yield was not established.",
    source_type="news",
    status=EvidenceStatus.REPORTED,
    first_published_at=base,
    last_updated_at=base,
    retrieved_at=base + timedelta(minutes=2),
    available_to_model_at=base + timedelta(minutes=3),
)

correction = EvidenceRecord(
    source_uri="https://example.test/report",
    title="Prototype report corrected",
    body="The device generated light but had not produced a functioning chip.",
    source_type="news",
    status=EvidenceStatus.CORROBORATED,
    first_published_at=base,
    last_updated_at=base + timedelta(hours=5),
    retrieved_at=base + timedelta(hours=5, minutes=1),
    available_to_model_at=base + timedelta(hours=5, minutes=2),
)

with SQLiteRepository() as repository:
    repository.add_evidence(early)
    repository.add_evidence(correction)

    historical_view = repository.list_evidence_as_of(base + timedelta(hours=1))
    current_view = repository.list_evidence_as_of(base + timedelta(hours=6))

    assert [item.evidence_id for item in historical_view] == [early.evidence_id]
    assert {item.evidence_id for item in current_view} == {
        early.evidence_id,
        correction.evidence_id,
    }

print("point-in-time example passed")
