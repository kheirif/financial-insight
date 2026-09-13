"""Synthetic offline claim-to-event and temporal hypothesis-graph replay."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile

from causal_investment_engine import (
    CausalEdge, ClaimMention, EntityDefinition, EntityType, Event, EvidenceRecord,
    EvidenceSpan, EvidenceStatus, Horizon, MentionStatus, ResearchReview,
    ReviewDecision, ReviewRole, ReviewTargetType, SourceTier, SQLiteResearchRepository,
    StructuredClaim,
)
from causal_investment_engine.assemblies import EventAssembly, EventAssemblyService
from causal_investment_engine.graph import TemporalGraphSnapshot

T = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
ONTOLOGY = "synthetic-temporal-ontology-v1"
PROVENANCE = dict(method_version="synthetic-manual-v1", model_version="manual-fixture-v1",
                  prompt_version="none-manual-v1", ontology_version=ONTOLOGY,
                  data_snapshot_id="synthetic-temporal-inputs-v1")


def at(minutes: int) -> datetime:
    return T + timedelta(minutes=minutes)


def prepare_assembly(repo: SQLiteResearchRepository) -> tuple[Event, EventAssembly]:
    """Persist synthetic inputs; return the unpersisted supplied event and assembly."""
    content = "Synthetic Tool reports a capacity expansion."
    for key, text in (("release", content), ("identity", "Synthetic registry declarations."),
                      ("review", "Synthetic analyst rationale; no causal identification.")):
        repo.append_evidence(EvidenceRecord(
            evidence_id=f"temporal-{key}", document_family_id=f"temporal-family-{key}",
            source_name="Synthetic IR", source_tier=SourceTier.PRIMARY,
            evidence_status=EvidenceStatus.REPORTED, title=f"Synthetic {key}",
            raw_content=text, content_hash=EvidenceRecord.sha256(text),
            first_published_at=at(-2), retrieved_at=at(-1), available_to_model_at=T,
        ))
    claim = StructuredClaim(
        claim_id="temporal-claim", claim_family_id="temporal-claim-family",
        claim_type="capacity_expansion", statement=content, status=EvidenceStatus.REPORTED,
        spans=(EvidenceSpan("temporal-release", 0, len(content), content),),
        information_cutoff=T, generated_at=at(1), available_to_model_at=at(2),
        extractor_version="manual-fixture-v1", model_version=PROVENANCE["model_version"],
        prompt_version=PROVENANCE["prompt_version"], ontology_version=ONTOLOGY,
        data_snapshot_id=PROVENANCE["data_snapshot_id"],
    )
    repo.append_claim(claim)
    repo.append_entity_definition(EntityDefinition(
        entity_id="temporal-tool", entity_version_id="temporal-tool-v1",
        entity_type=EntityType.TECHNOLOGY, canonical_name="Synthetic Tool", aliases=(),
        ontology_version=ONTOLOGY, evidence_ids=("temporal-identity",),
        observed_at=T, available_to_model_at=at(2), enabled=True,
    ))
    repo.append_claim_mention(ClaimMention(
        mention_id="temporal-mention", claim_id=claim.claim_id,
        span=EvidenceSpan("temporal-release", 0, 14, "Synthetic Tool"),
        status=MentionStatus.RESOLVED, entity_version_ids=("temporal-tool-v1",),
        basis_evidence_ids=("temporal-identity",), information_cutoff=at(3),
        generated_at=at(4), available_to_model_at=at(5), method="synthetic-manual",
        method_version="1", ontology_version=ONTOLOGY,
        data_snapshot_id=PROVENANCE["data_snapshot_id"],
    ))
    repo.append_review(ResearchReview(
        review_id="temporal-claim-review", target_type=ReviewTargetType.CLAIM,
        target_id=claim.claim_id, decision=ReviewDecision.ACCEPT, reviewer_id="synthetic-analyst",
        role=ReviewRole.REVIEW, rationale="Retain the declared report for research.",
        evidence_ids=("temporal-review",), information_cutoff=at(6),
        generated_at=at(7), available_to_model_at=at(8), **PROVENANCE,
    ))
    assembly = EventAssembly(
        assembly_id="temporal-assembly", event_id="temporal-event", claim_ids=(claim.claim_id,),
        mention_ids=("temporal-mention",), entity_version_ids=("temporal-tool-v1",),
        review_ids=("temporal-claim-review",),
        evidence_ids=("temporal-release", "temporal-identity", "temporal-review"),
        information_cutoff=at(9), generated_at=at(10), available_to_model_at=at(11), **PROVENANCE,
    )
    event = Event(
        event_id=assembly.event_id, title="Synthetic capacity report", first_published_at=at(-2),
        retrieved_at=at(-1), available_to_model_at=assembly.available_to_model_at,
        source_name="Synthetic IR", source_tier=SourceTier.PRIMARY,
        evidence_status=EvidenceStatus.REPORTED, event_type=claim.claim_type, summary=content,
        entities=("temporal-tool",), evidence_ids=assembly.evidence_ids,
        novelty_score=0.0, surprise_score=0.0, magnitude_score=0.0, confidence=0.0,
    )
    return event, assembly


def prepare_graph(repo: SQLiteResearchRepository, assembly: EventAssembly) -> TemporalGraphSnapshot:
    """Persist synthetic graph inputs; return an unpersisted horizon-specific snapshot."""
    for key, kind in (("output", EntityType.PRODUCT), ("fcf", EntityType.FINANCIAL_DRIVER)):
        repo.append_entity_definition(EntityDefinition(
            entity_id=f"temporal-{key}", entity_version_id=f"temporal-{key}-v1",
            entity_type=kind, canonical_name=f"Synthetic {key}", aliases=(),
            ontology_version=ONTOLOGY, evidence_ids=("temporal-identity",),
            observed_at=T, available_to_model_at=at(2), enabled=True,
        ))
    for key, source, target, lag in (("out", "tool", "output", 0),
                                     ("feedback", "output", "tool", 30),
                                     ("financial", "output", "fcf", 90)):
        repo.append_causal_edge(CausalEdge(
            edge_id=f"temporal-edge-{key}", event_id=assembly.event_id,
            source_node=f"temporal-{source}", target_node=f"temporal-{target}", sign=1,
            lag_min_days=lag, lag_max_days=lag + 30, prior_probability=0.5,
            posterior_probability=0.5, strength_mean=0.0, strength_std=1.0,
            evidence_ids=("temporal-release",), falsifiers=("Synthetic qualification fails.",),
            mechanism="Supplied synthetic hypothesis; effect size has not been estimated.",
            information_cutoff=at(12), generated_at=at(13),
            model_version=PROVENANCE["model_version"], data_snapshot_id=PROVENANCE["data_snapshot_id"],
        ))
    repo.append_review(ResearchReview(
        review_id="temporal-edge-review", target_type=ReviewTargetType.CAUSAL_EDGE,
        target_id="temporal-edge-financial", decision=ReviewDecision.ACCEPT,
        reviewer_id="synthetic-analyst", role=ReviewRole.REVIEW,
        rationale="Retain a falsifiable hypothesis; this is not identified causality.",
        evidence_ids=("temporal-review",), information_cutoff=at(15),
        generated_at=at(16), available_to_model_at=at(17), **PROVENANCE,
    ))
    return TemporalGraphSnapshot(
        snapshot_id="temporal-graph", assembly_id=assembly.assembly_id,
        edge_ids=("temporal-edge-out", "temporal-edge-feedback", "temporal-edge-financial"),
        entity_version_ids=("temporal-tool-v1", "temporal-output-v1", "temporal-fcf-v1"),
        review_ids=("temporal-edge-review",), evidence_ids=assembly.evidence_ids,
        horizon=Horizon.FUNDAMENTAL_1Q_8Q, information_cutoff=at(18),
        generated_at=at(19), available_to_model_at=at(20), **PROVENANCE,
    )


def _check(condition: bool) -> None:
    if not condition:
        raise AssertionError("synthetic temporal replay check failed")


def run_walkthrough(database: str | Path) -> dict[str, object]:
    with SQLiteResearchRepository(database) as repo:
        event, assembly = prepare_assembly(repo)
        service = EventAssemblyService(repo)
        _check(service.submit(event, assembly).inserted)
        _check(not service.submit(event, assembly).inserted)
        _check(repo.get_event_assembly(assembly.assembly_id, as_of=at(10)) is None)
        graph = prepare_graph(repo, assembly)
        _check(repo.append_temporal_graph_snapshot(graph).inserted)
        _check(repo.get_temporal_graph_snapshot(graph.snapshot_id, as_of=at(19)) is None)
        edge = next(e for e in repo.list_causal_edges() if e.edge_id == "temporal-edge-feedback")
        zero_feedback = replace(edge, edge_id="temporal-edge-zero-feedback", lag_min_days=0)
        repo.append_causal_edge(zero_feedback)
        invalid = replace(graph, snapshot_id="temporal-invalid-cycle", edge_ids=tuple(
            zero_feedback.edge_id if value == edge.edge_id else value for value in graph.edge_ids
        ))
        try:
            repo.append_temporal_graph_snapshot(invalid)
        except ValueError:
            pass
        else:
            raise AssertionError("contemporaneous cycle was accepted")
        _check(repo.get_temporal_graph_snapshot(invalid.snapshot_id) is None)
        review = repo.get_review("temporal-edge-review")
        repo.append_review(replace(
            review, review_id="temporal-edge-review-rejected", decision=ReviewDecision.REJECT,
            supersedes_review_id=review.review_id, information_cutoff=at(30),
            generated_at=at(31), available_to_model_at=at(32),
        ))
        _check(not repo.append_temporal_graph_snapshot(graph).inserted)
    with SQLiteResearchRepository(database) as repo:
        _check(repo.get_event_assembly(assembly.assembly_id, as_of=at(11)) == assembly)
        _check(repo.get_temporal_graph_snapshot(graph.snapshot_id, as_of=at(20)) == graph)
        _check(repo.get_review(graph.review_ids[0]).decision is ReviewDecision.ACCEPT)
    return {
        "fixture_only": True, "assembly_id": assembly.assembly_id, "snapshot_id": graph.snapshot_id,
        "horizon": graph.horizon.value, "strictly_lagged_cycle_allowed": True,
        "contemporaneous_cycle_rejected": True, "financial_driver_reachable": True,
        "historical_review_pins_preserved": True,
        "causal_validity": "unestablished; structural checks and review acceptance retain hypotheses",
        "unmet_gates": ["independent real-data labels", "causal identification", "forecast promotion"],
    }


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        print(json.dumps(run_walkthrough(Path(directory) / "temporal.sqlite3"), indent=2))
