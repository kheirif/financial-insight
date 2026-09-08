from __future__ import annotations

from datetime import datetime, timedelta, timezone

from causal_investment_engine.contracts import (
    CausalEdge,
    EvidenceRecord,
    EvidenceStatus,
    Event,
    Forecast,
    Horizon,
    LineageRelation,
    Scenario,
    SourceTier,
)


UTC = timezone.utc


def timestamp(day: int, hour: int = 12, minute: int = 0) -> datetime:
    return datetime(2026, 1, day, hour, minute, tzinfo=UTC)


def make_evidence(
    evidence_id: str,
    *,
    content: str | None = None,
    available_at: datetime | None = None,
    family_id: str = "family-1",
    status: EvidenceStatus = EvidenceStatus.REPORTED,
    parent_evidence_id: str | None = None,
    relation: LineageRelation | None = None,
) -> EvidenceRecord:
    available = available_at or timestamp(1)
    raw_content = content or f"content for {evidence_id}"
    retrieved = available - timedelta(minutes=1)
    published = retrieved - timedelta(hours=1)
    return EvidenceRecord(
        evidence_id=evidence_id,
        document_family_id=family_id,
        source_name="Example News",
        source_tier=SourceTier.HIGH_TRUST_NEWS,
        evidence_status=status,
        title=f"Title for {evidence_id}",
        raw_content=raw_content,
        content_hash=EvidenceRecord.sha256(raw_content),
        first_published_at=published,
        retrieved_at=retrieved,
        available_to_model_at=available,
        canonical_url=f"https://example.test/{evidence_id}",
        parent_evidence_id=parent_evidence_id,
        lineage_relation=relation,
    )


def make_event(
    event_id: str,
    evidence_ids: tuple[str, ...],
    *,
    available_at: datetime | None = None,
    status: EvidenceStatus = EvidenceStatus.REPORTED,
    parent_event_id: str | None = None,
    relation: LineageRelation | None = None,
) -> Event:
    available = available_at or timestamp(1, 13)
    retrieved = available - timedelta(minutes=1)
    published = retrieved - timedelta(minutes=30)
    return Event(
        event_id=event_id,
        title=f"Event {event_id}",
        first_published_at=published,
        retrieved_at=retrieved,
        available_to_model_at=available,
        source_name="Example News",
        source_tier=SourceTier.HIGH_TRUST_NEWS,
        evidence_status=status,
        event_type="technology_milestone",
        summary=f"Summary for {event_id}",
        entities=("NVDA", "ASML"),
        evidence_ids=evidence_ids,
        novelty_score=0.8,
        surprise_score=0.4,
        magnitude_score=0.7,
        confidence=0.75,
        parent_event_id=parent_event_id,
        lineage_relation=relation,
        tags=("semiconductors",),
    )


def make_edge(
    *,
    event_id: str = "event-1",
    evidence_ids: tuple[str, ...] = ("evidence-1",),
    cutoff: datetime | None = None,
) -> CausalEdge:
    information_cutoff = cutoff or timestamp(1, 13)
    return CausalEdge(
        edge_id="edge-1",
        event_id=event_id,
        source_node="domestic_lithography_capacity",
        target_node="foreign_equipment_demand",
        sign=-1,
        lag_min_days=180,
        lag_max_days=1095,
        prior_probability=0.35,
        posterior_probability=0.45,
        strength_mean=-0.2,
        strength_std=0.1,
        evidence_ids=evidence_ids,
        falsifiers=("No customer qualification within three years",),
        mechanism="Domestic substitution can reduce foreign equipment demand.",
        generated_at=information_cutoff + timedelta(minutes=5),
        information_cutoff=information_cutoff,
        model_version="rules-v1",
        data_snapshot_id="snapshot-1",
    )


def make_scenarios(
    *,
    event_id: str = "event-1",
    evidence_ids: tuple[str, ...] = ("evidence-1",),
    cutoff: datetime | None = None,
) -> tuple[Scenario, ...]:
    information_cutoff = cutoff or timestamp(1, 13)
    generated_at = information_cutoff + timedelta(minutes=10)
    common = dict(
        scenario_set_id="scenario-set-1",
        event_id=event_id,
        horizon=Horizon.STRUCTURAL_2Y_5Y,
        generated_at=generated_at,
        information_cutoff=information_cutoff,
        evidence_ids=evidence_ids,
        model_version="scenario-v1",
        data_snapshot_id="snapshot-1",
    )
    return (
        Scenario(
            scenario_id="scenario-base",
            name="base",
            probability=0.6,
            ordinal=0,
            assumptions=("Progress continues but qualification remains slow",),
            **common,
        ),
        Scenario(
            scenario_id="scenario-upside",
            name="rapid_substitution",
            probability=0.2,
            ordinal=1,
            assumptions=("Commercial qualification arrives earlier than expected",),
            **common,
        ),
        Scenario(
            scenario_id="scenario-downside",
            name="stalled_progress",
            probability=0.2,
            ordinal=2,
            assumptions=("Reliability and yield bottlenecks persist",),
            **common,
        ),
    )


def make_forecast(
    *,
    event_id: str = "event-1",
    evidence_ids: tuple[str, ...] = ("evidence-1",),
    cutoff: datetime | None = None,
) -> Forecast:
    information_cutoff = cutoff or timestamp(1, 13)
    return Forecast(
        forecast_id="forecast-1",
        event_id=event_id,
        scenario_id="scenario-base",
        ticker="ASML",
        horizon=Horizon.STRUCTURAL_2Y_5Y,
        generated_at=information_cutoff + timedelta(minutes=15),
        information_cutoff=information_cutoff,
        scenario_name="base",
        scenario_probability=0.6,
        revenue_delta_pct=(-5.0, -1.0),
        eps_delta_pct=(-8.0, -1.0),
        fair_value_delta_pct=(-10.0, -2.0),
        expected_return_pct=(-8.0, 2.0),
        confidence=0.45,
        priced_in_estimate=0.3,
        evidence_ids=evidence_ids,
        monitoring_triggers=("Customer qualification", "Production throughput"),
        model_version="forecast-v1",
        data_snapshot_id="snapshot-1",
    )
