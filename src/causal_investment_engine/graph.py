"""Immutable temporal graph selections and deterministic topology checks.

Passing these checks retains a structurally admissible hypothesis. It does not
establish semantic support, causal identification, or investment performance.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime

from .claims import _text
from .contracts import CausalEdge, Horizon, _contract_datetime_utc
from .entities import EntityDefinition, EntityType, _strings


@dataclass(frozen=True, slots=True)
class TemporalGraphSnapshot:
    """One explicit graph selection with pinned inputs and analytical provenance.

    Construction checks local fields only. The repository verifies persisted
    references, availability at the cutoff, and the selected graph's topology.
    Review acceptance is a supplied decision, not evidence of causal validity.
    """

    snapshot_id: str
    assembly_id: str
    edge_ids: tuple[str, ...]
    entity_version_ids: tuple[str, ...]
    review_ids: tuple[str, ...]
    evidence_ids: tuple[str, ...]
    horizon: Horizon
    information_cutoff: datetime
    generated_at: datetime
    available_to_model_at: datetime
    method_version: str
    model_version: str
    prompt_version: str
    ontology_version: str
    data_snapshot_id: str

    def __post_init__(self) -> None:
        for name in (
            "snapshot_id", "assembly_id", "method_version", "model_version",
            "prompt_version", "ontology_version", "data_snapshot_id",
        ):
            _text(name, getattr(self, name))
        for name in ("edge_ids", "entity_version_ids", "review_ids", "evidence_ids"):
            object.__setattr__(self, name, _strings(
                name, getattr(self, name), allow_empty=name == "review_ids"
            ))
        if not isinstance(self.horizon, Horizon):
            raise ValueError("horizon must be a Horizon")
        for name in ("information_cutoff", "generated_at", "available_to_model_at"):
            object.__setattr__(self, name, _contract_datetime_utc(name, getattr(self, name)))
        if not self.information_cutoff <= self.generated_at <= self.available_to_model_at:
            raise ValueError(
                "graph snapshot requires information_cutoff <= generated_at "
                "<= available_to_model_at"
            )


def validate_temporal_graph(
    edges: tuple[CausalEdge, ...], entities: tuple[EntityDefinition, ...]
) -> None:
    """Validate exact declared nodes, contemporaneous acyclicity, and driver paths.

    Stable entity IDs identify nodes, each pinned to exactly one enabled version.
    An interval beginning at zero can act contemporaneously, even if its maximum
    is positive. Cycles are allowed only when strictly positive minimum lags
    break every contemporaneous cycle. Every non-driver must reach a declared
    financial driver through the full graph; dead ends downstream of drivers
    are checked as well. Parallel hypotheses remain separate edges.

    Both traversals are iterative and linear in nodes plus edges, including for
    long paths and lagged cycles. This pure check does not resolve references,
    select entity versions, or infer causality from graph structure.
    """
    if not isinstance(edges, tuple) or not edges or any(
        not isinstance(edge, CausalEdge) for edge in edges
    ):
        raise ValueError("edges must be a non-empty tuple of CausalEdge values")
    if not isinstance(entities, tuple) or not entities or any(
        not isinstance(entity, EntityDefinition) for entity in entities
    ):
        raise ValueError("entities must be a non-empty tuple of EntityDefinition values")
    if len({edge.edge_id for edge in edges}) != len(edges):
        raise ValueError("edge IDs must be unique within a graph")
    if len({entity.entity_version_id for entity in entities}) != len(entities):
        raise ValueError("entity version IDs must be unique within a graph")
    if len({entity.entity_id for entity in entities}) != len(entities):
        raise ValueError("each graph node must pin exactly one entity version")
    for entity in entities:
        if not entity.enabled:
            raise ValueError(f"graph entity version must be enabled: {entity.entity_version_id}")
    for edge in edges:
        for name in ("lag_min_days", "lag_max_days"):
            value = getattr(edge, name)
            if type(value) is not int or value < 0:
                raise ValueError(
                    f"{name} must be a non-negative integer, not a boolean or float: "
                    f"{edge.edge_id}"
                )
        if edge.lag_max_days < edge.lag_min_days:
            raise ValueError(f"invalid lag interval: {edge.edge_id}")

    nodes = {entity.entity_id for entity in entities}
    endpoints = {node for edge in edges for node in (edge.source_node, edge.target_node)}
    if endpoints != nodes:
        missing = sorted(endpoints - nodes)
        extra = sorted(nodes - endpoints)
        raise ValueError(
            "graph nodes must exactly match pinned stable entity IDs; "
            f"missing entity definitions: {missing}; unused entity definitions: {extra}"
        )

    zero_lag_targets: dict[str, list[str]] = {node: [] for node in nodes}
    zero_lag_indegree = dict.fromkeys(nodes, 0)
    predecessors: dict[str, list[str]] = {node: [] for node in nodes}
    for edge in edges:
        predecessors[edge.target_node].append(edge.source_node)
        if edge.lag_min_days == 0:
            zero_lag_targets[edge.source_node].append(edge.target_node)
            zero_lag_indegree[edge.target_node] += 1

    pending = deque(node for node, degree in zero_lag_indegree.items() if degree == 0)
    visited_count = 0
    while pending:
        node = pending.popleft()
        visited_count += 1
        for target in zero_lag_targets[node]:
            zero_lag_indegree[target] -= 1
            if zero_lag_indegree[target] == 0:
                pending.append(target)
    if visited_count != len(nodes):
        raise ValueError("graph contains a contemporaneous cycle (minimum lag zero)")

    reaches_driver = {
        entity.entity_id for entity in entities
        if entity.entity_type is EntityType.FINANCIAL_DRIVER
    }
    pending = deque(reaches_driver)
    while pending:
        node = pending.popleft()
        for predecessor in predecessors[node]:
            if predecessor not in reaches_driver:
                reaches_driver.add(predecessor)
                pending.append(predecessor)
    unreachable = nodes - reaches_driver
    if unreachable:
        raise ValueError(
            "graph nodes lack a path to a financial driver "
            "(every sink must be a financial driver): "
            f"{sorted(unreachable)}"
        )
