"""Immutable, explicitly pinned claims-to-event assembly declarations."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from .claims import _text
from .contracts import Event, _contract_datetime_utc
from .entities import _strings

if TYPE_CHECKING:
    from .repository import AppendResult, SQLiteResearchRepository


@dataclass(frozen=True, slots=True)
class EventAssembly:
    """Pin the research inputs and analytical provenance of one supplied event.

    References identify exact immutable records, including chosen review
    versions. Reviews retain their supplied decisions; including a review does
    not imply acceptance, authenticate an identity, or establish causal validity.
    The repository validates persisted references and their cutoff visibility.
    """

    assembly_id: str
    event_id: str
    claim_ids: tuple[str, ...]
    mention_ids: tuple[str, ...]
    entity_version_ids: tuple[str, ...]
    review_ids: tuple[str, ...]
    evidence_ids: tuple[str, ...]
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
            "assembly_id", "event_id", "method_version", "model_version",
            "prompt_version", "ontology_version", "data_snapshot_id",
        ):
            _text(name, getattr(self, name))
        for name in ("claim_ids", "mention_ids", "entity_version_ids", "review_ids", "evidence_ids"):
            object.__setattr__(self, name, _strings(
                name, getattr(self, name), allow_empty=name == "review_ids",
            ))
        for name in ("information_cutoff", "generated_at", "available_to_model_at"):
            object.__setattr__(self, name, _contract_datetime_utc(name, getattr(self, name)))
        if not self.information_cutoff <= self.generated_at <= self.available_to_model_at:
            raise ValueError(
                "assembly requires information_cutoff <= generated_at <= available_to_model_at"
            )


class EventAssemblyService:
    """Atomically submit a supplied event and its explicit research input pins."""

    def __init__(self, repository: SQLiteResearchRepository) -> None:
        self._repository = repository

    def submit(self, event: Event, assembly: EventAssembly) -> AppendResult:
        if not isinstance(event, Event):
            raise ValueError("event must be an Event")
        if not isinstance(assembly, EventAssembly):
            raise ValueError("assembly must be an EventAssembly")
        return self._repository.append_event_assembly(event, assembly)
