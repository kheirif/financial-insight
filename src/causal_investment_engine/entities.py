"""Versioned entity declarations and explicit, auditable mention decisions."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import TYPE_CHECKING

from .claims import EvidenceSpan, _text
from .contracts import _contract_datetime_utc

if TYPE_CHECKING:
    from .repository import AppendResult, SQLiteResearchRepository


class EntityType(str, Enum):
    ISSUER = "issuer"
    SECURITY = "security"
    PRIVATE_COMPANY = "private_company"
    GOVERNMENT = "government"
    POLICY = "policy"
    PRODUCT = "product"
    TECHNOLOGY = "technology"
    GEOGRAPHY = "geography"
    FINANCIAL_DRIVER = "financial_driver"


class MentionStatus(str, Enum):
    UNRESOLVED = "unresolved"
    AMBIGUOUS = "ambiguous"
    RESOLVED = "resolved"


def _strings(name: str, values: tuple[str, ...], *, allow_empty: bool = False) -> tuple[str, ...]:
    if not isinstance(values, tuple) or (not values and not allow_empty):
        raise ValueError(f"{name} must be a {'possibly empty' if allow_empty else 'non-empty'} tuple")
    for value in values:
        _text(name, value)
    if len(set(values)) != len(values):
        raise ValueError(f"{name} must be unique")
    return tuple(sorted(values))


@dataclass(frozen=True, slots=True)
class EntityDefinition:
    """One evidence-backed registry declaration, not an authenticated identity."""

    entity_id: str
    entity_version_id: str
    entity_type: EntityType
    canonical_name: str
    aliases: tuple[str, ...]
    ontology_version: str
    evidence_ids: tuple[str, ...]
    observed_at: datetime
    available_to_model_at: datetime
    enabled: bool
    supersedes_entity_version_id: str | None = None

    def __post_init__(self) -> None:
        for name in ("entity_id", "entity_version_id", "canonical_name", "ontology_version"):
            _text(name, getattr(self, name))
        if not isinstance(self.entity_type, EntityType):
            raise ValueError("entity_type must be an EntityType")
        if not isinstance(self.enabled, bool):
            raise ValueError("enabled must be a bool")
        object.__setattr__(self, "aliases", _strings("aliases", self.aliases, allow_empty=True))
        object.__setattr__(self, "evidence_ids", _strings("evidence_ids", self.evidence_ids))
        for name in ("observed_at", "available_to_model_at"):
            object.__setattr__(self, name, _contract_datetime_utc(name, getattr(self, name)))
        if self.available_to_model_at < self.observed_at:
            raise ValueError("available_to_model_at cannot precede observed_at")
        if self.supersedes_entity_version_id is not None:
            _text("supersedes_entity_version_id", self.supersedes_entity_version_id)
            if self.supersedes_entity_version_id == self.entity_version_id:
                raise ValueError("entity version cannot supersede itself")


@dataclass(frozen=True, slots=True)
class ClaimMention:
    """A supplied decision about one exact cited mention, with explicit candidates.

    A resolved record is an auditable declaration, not proof that a name or ticker
    uniquely identifies an entity. New decisions supersede earlier records.
    """

    mention_id: str
    claim_id: str
    span: EvidenceSpan
    status: MentionStatus
    entity_version_ids: tuple[str, ...]
    basis_evidence_ids: tuple[str, ...]
    information_cutoff: datetime
    generated_at: datetime
    available_to_model_at: datetime
    method: str
    method_version: str
    ontology_version: str
    data_snapshot_id: str
    supersedes_mention_id: str | None = None

    def __post_init__(self) -> None:
        for name in ("mention_id", "claim_id", "method", "method_version",
                     "ontology_version", "data_snapshot_id"):
            _text(name, getattr(self, name))
        if not isinstance(self.span, EvidenceSpan):
            raise ValueError("span must be an EvidenceSpan")
        if not isinstance(self.status, MentionStatus):
            raise ValueError("status must be a MentionStatus")
        object.__setattr__(self, "entity_version_ids", _strings(
            "entity_version_ids", self.entity_version_ids, allow_empty=True
        ))
        object.__setattr__(self, "basis_evidence_ids", _strings(
            "basis_evidence_ids", self.basis_evidence_ids
        ))
        size = len(self.entity_version_ids)
        if (self.status is MentionStatus.UNRESOLVED and size != 0
                or self.status is MentionStatus.AMBIGUOUS and size < 2
                or self.status is MentionStatus.RESOLVED and size != 1):
            raise ValueError("candidate count must agree with mention status")
        for name in ("information_cutoff", "generated_at", "available_to_model_at"):
            object.__setattr__(self, name, _contract_datetime_utc(name, getattr(self, name)))
        if not self.information_cutoff <= self.generated_at <= self.available_to_model_at:
            raise ValueError("mention requires information_cutoff <= generated_at <= available_to_model_at")
        if self.supersedes_mention_id is not None:
            _text("supersedes_mention_id", self.supersedes_mention_id)
            if self.supersedes_mention_id == self.mention_id:
                raise ValueError("mention cannot supersede itself")


class EntityResolutionService:
    """Find exact declared-name candidates; record only explicitly supplied decisions."""

    def __init__(self, repository: SQLiteResearchRepository) -> None:
        self._repository = repository

    def candidates(
        self, mention_text: str, *, as_of: datetime, ontology_version: str
    ) -> tuple[EntityDefinition, ...]:
        """Use latest visible versions, without selecting or persisting an identity.

        Matching is exact and case-sensitive. No normalization, fuzzy matching,
        ticker inference, or fallback to superseded aliases occurs.
        """
        _text("mention_text", mention_text)
        _text("ontology_version", ontology_version)
        cutoff = _contract_datetime_utc("as_of", as_of)
        return tuple(
            record for record in self._repository.list_entities(as_of=cutoff)
            if record.enabled and record.ontology_version == ontology_version
            and (mention_text == record.canonical_name or mention_text in record.aliases)
        )

    def submit(self, records: tuple[ClaimMention, ...]) -> tuple[AppendResult, ...]:
        if not isinstance(records, tuple) or not records or any(
            not isinstance(record, ClaimMention) for record in records
        ):
            raise ValueError("records must be a non-empty tuple of ClaimMention values")
        if len({record.mention_id for record in records}) != len(records):
            raise ValueError("mention IDs in a submission must be unique")
        return self._repository.append_claim_mentions(records)
