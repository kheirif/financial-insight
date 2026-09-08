from datetime import datetime, timedelta, timezone

from causal_investment_engine import EvidenceRecord, EvidenceStatus


BASE = datetime(2026, 1, 2, 14, 0, tzinfo=timezone.utc)


def evidence(
    *,
    source_uri: str = "https://example.test/a",
    title: str = "Report",
    body: str = "A material event was reported.",
    status: EvidenceStatus = EvidenceStatus.REPORTED,
    available_offset_minutes: int = 3,
) -> EvidenceRecord:
    available = BASE + timedelta(minutes=available_offset_minutes)
    return EvidenceRecord(
        source_uri=source_uri,
        title=title,
        body=body,
        source_type="news",
        status=status,
        first_published_at=BASE,
        last_updated_at=BASE,
        retrieved_at=BASE + timedelta(minutes=2),
        available_to_model_at=available,
    )
