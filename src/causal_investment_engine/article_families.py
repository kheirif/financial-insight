from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from hashlib import sha256
import json
from typing import TYPE_CHECKING

from .contracts import EvidenceRecord, _contract_datetime_utc

if TYPE_CHECKING:
    from .repository import AppendResult, SQLiteResearchRepository


class ArticleRelationType(str, Enum):
    EXACT_COPY = "exact_copy"
    DECLARED_SYNDICATION = "declared_syndication"


def _require_utf8_text(name: str, value: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError(f"{name} must be valid UTF-8 text") from exc


def _canonical_ids(
    name: str, values: tuple[str, ...], *, allow_empty: bool = False
) -> tuple[str, ...]:
    if not isinstance(values, tuple):
        raise ValueError(f"{name} must be a tuple of unique non-empty strings")
    if not allow_empty and not values:
        raise ValueError(f"{name} requires at least one value")
    for value in values:
        _require_utf8_text(name, value)
    if len(set(values)) != len(values):
        raise ValueError(f"{name} values must be unique")
    return tuple(sorted(values))


def _observation_times(
    observed_at: datetime, available_to_model_at: datetime
) -> tuple[datetime, datetime]:
    observed = _contract_datetime_utc("observed_at", observed_at)
    available = _contract_datetime_utc(
        "available_to_model_at", available_to_model_at
    )
    if available < observed:
        raise ValueError("available_to_model_at cannot precede observed_at")
    return observed, available


@dataclass(frozen=True, slots=True)
class ArticleRelationship:
    """An immutable, separately observed relationship between evidence versions.

    Exact copies have unordered endpoints; syndication points from a supplied
    copy to its declared origin and needs persisted evidence for the declaration.
    Construction does not authenticate declarations or authorize content use.
    """

    relationship_id: str
    evidence_id: str
    related_evidence_id: str
    relation_type: ArticleRelationType
    observed_at: datetime
    available_to_model_at: datetime
    method: str
    method_version: str
    basis_evidence_id: str | None = None

    def __post_init__(self) -> None:
        for name in (
            "relationship_id", "evidence_id", "related_evidence_id", "method",
            "method_version",
        ):
            _require_utf8_text(name, getattr(self, name))
        if not isinstance(self.relation_type, ArticleRelationType):
            raise ValueError("relation_type must be an ArticleRelationType")
        if self.evidence_id == self.related_evidence_id:
            raise ValueError("article relationship endpoints must be distinct")
        if self.basis_evidence_id is not None:
            _require_utf8_text("basis_evidence_id", self.basis_evidence_id)
        if self.relation_type is ArticleRelationType.DECLARED_SYNDICATION:
            if self.basis_evidence_id is None:
                raise ValueError("declared syndication requires basis_evidence_id")
        else:
            evidence_id, related_evidence_id = sorted(
                (self.evidence_id, self.related_evidence_id)
            )
            object.__setattr__(self, "evidence_id", evidence_id)
            object.__setattr__(self, "related_evidence_id", related_evidence_id)
        observed, available = _observation_times(
            self.observed_at, self.available_to_model_at
        )
        object.__setattr__(self, "observed_at", observed)
        object.__setattr__(self, "available_to_model_at", available)


@dataclass(frozen=True, slots=True)
class ArticleRelationshipRetraction:
    """A later withdrawal; the referenced relationship remains in audit history."""

    retraction_id: str
    relationship_id: str
    observed_at: datetime
    available_to_model_at: datetime
    reason: str
    method: str
    method_version: str
    basis_evidence_id: str

    def __post_init__(self) -> None:
        for name in (
            "retraction_id", "relationship_id", "reason", "method",
            "method_version", "basis_evidence_id",
        ):
            _require_utf8_text(name, getattr(self, name))
        observed, available = _observation_times(
            self.observed_at, self.available_to_model_at
        )
        object.__setattr__(self, "observed_at", observed)
        object.__setattr__(self, "available_to_model_at", available)


@dataclass(frozen=True, slots=True)
class ArticleFamily:
    """A derived component at one cutoff, not a persistent document-family ID."""

    as_of: datetime
    evidence_ids: tuple[str, ...]
    relationship_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "as_of", _contract_datetime_utc("as_of", self.as_of)
        )
        object.__setattr__(
            self, "evidence_ids", _canonical_ids("evidence_ids", self.evidence_ids)
        )
        object.__setattr__(
            self, "relationship_ids",
            _canonical_ids("relationship_ids", self.relationship_ids, allow_empty=True),
        )


def _derive_article_families(
    evidence_ids: tuple[str, ...],
    relationships: tuple[ArticleRelationship, ...],
    *,
    as_of: datetime,
) -> tuple[ArticleFamily, ...]:
    """Group a repository's visible evidence and active links without inference."""
    cutoff = _contract_datetime_utc("as_of", as_of)
    ordered_ids = _canonical_ids("evidence_ids", evidence_ids, allow_empty=True)
    parent = {evidence_id: evidence_id for evidence_id in ordered_ids}

    def root(evidence_id: str) -> str:
        while parent[evidence_id] != evidence_id:
            parent[evidence_id] = parent[parent[evidence_id]]
            evidence_id = parent[evidence_id]
        return evidence_id

    for relationship in relationships:
        if (
            relationship.evidence_id not in parent
            or relationship.related_evidence_id not in parent
        ):
            raise ValueError("relationship endpoints must be in the visible evidence set")
        if relationship.available_to_model_at > cutoff:
            raise ValueError("relationship must be visible at as_of")
        left, right = sorted(
            (root(relationship.evidence_id), root(relationship.related_evidence_id))
        )
        parent[right] = left

    members: dict[str, list[str]] = {}
    links: dict[str, list[str]] = {}
    for evidence_id in ordered_ids:
        members.setdefault(root(evidence_id), []).append(evidence_id)
    for relationship in relationships:
        links.setdefault(root(relationship.evidence_id), []).append(
            relationship.relationship_id
        )
    return tuple(
        ArticleFamily(
            as_of=cutoff,
            evidence_ids=tuple(members[family_root]),
            relationship_ids=tuple(links.get(family_root, ())),
        )
        for family_root in sorted(members)
    )


class ArticleFamilyService:
    """Record exact raw-content equality among explicitly selected evidence.

    The service neither retrieves content nor infers origin, claim agreement,
    licensing rights, or links from titles and document-family identifiers.
    """

    def __init__(self, repository: SQLiteResearchRepository) -> None:
        self._repository = repository

    def record_exact_copies(
        self,
        evidence_ids: tuple[str, ...],
        *,
        observed_at: datetime,
        available_to_model_at: datetime,
    ) -> tuple[AppendResult, ...]:
        """Append a deterministic lexical star for each exact-content group.

        Empty and singleton inputs are valid. Every selected ID must already
        exist and be model-visible at observation, even if no match is found.
        Evidence reads cannot be invalidated by another append-only writer;
        the resulting relationship batch is persisted in one transaction.
        """
        # Local imports avoid a cycle when the repository imports the contracts.
        from .repository.errors import (
            PointInTimeIntegrityError,
            ReferentialIntegrityError,
        )

        ordered_ids = _canonical_ids("evidence_ids", evidence_ids, allow_empty=True)
        observed, available = _observation_times(
            observed_at, available_to_model_at
        )
        groups: dict[tuple[str, str], list[EvidenceRecord]] = {}
        for evidence_id in ordered_ids:
            evidence = self._repository.get_evidence(evidence_id)
            if evidence is None:
                raise ReferentialIntegrityError(f"unknown evidence ID: {evidence_id}")
            if evidence.available_to_model_at > observed:
                raise PointInTimeIntegrityError(
                    f"evidence {evidence_id!r} was unavailable at observed_at"
                )
            groups.setdefault(
                (evidence.content_hash, evidence.raw_content), []
            ).append(evidence)

        relationships: list[ArticleRelationship] = []
        for group in sorted(groups.values(), key=lambda items: items[0].evidence_id):
            first = group[0]
            for evidence in group[1:]:
                identity = {
                    "evidence_id": first.evidence_id,
                    "related_evidence_id": evidence.evidence_id,
                    "relation_type": ArticleRelationType.EXACT_COPY.value,
                    "observed_at": observed.isoformat(timespec="microseconds"),
                    "available_to_model_at": available.isoformat(timespec="microseconds"),
                    "method": "exact-content",
                    "method_version": "1",
                }
                digest = sha256(json.dumps(
                    identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False
                ).encode("utf-8")).hexdigest()
                relationships.append(ArticleRelationship(
                    relationship_id=f"article-relationship:sha256:{digest}",
                    evidence_id=first.evidence_id,
                    related_evidence_id=evidence.evidence_id,
                    relation_type=ArticleRelationType.EXACT_COPY,
                    observed_at=observed,
                    available_to_model_at=available,
                    method="exact-content",
                    method_version="1",
                ))
        return self._repository.append_article_relationships(tuple(relationships))
