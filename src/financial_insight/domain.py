"""Typed domain models for point-in-time research data.

The domain layer intentionally keeps evidence timestamps distinct.  Historical
visibility is governed by ``available_to_model_at`` rather than publication or
retrieval time.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
from hashlib import sha256
from typing import Any, Mapping


class EvidenceRelation(StrEnum):
    """Relationship between an evidence record and a prior version."""

    ORIGINAL = "original"
    CORRECTION = "correction"
    CONFIRMATION = "confirmation"
    DENIAL = "denial"
    SUPERSESSION = "supersession"


class ClaimStatus(StrEnum):
    """Evidence state assigned to an extracted claim."""

    RUMOR = "rumor"
    REPORTED = "reported"
    CORROBORATED = "corroborated"
    CONFIRMED = "confirmed"
    DENIED = "denied"
    SUPERSEDED = "superseded"


class ForecastHorizon(StrEnum):
    """Forecast horizons that must be evaluated independently."""

    IMMEDIATE = "1-5-trading-days"
    TACTICAL = "1-12-weeks"
    FUNDAMENTAL = "1-8-quarters"
    STRUCTURAL = "2-5-years"


def require_aware_utc(value: datetime, field_name: str) -> datetime:
    """Validate and normalize a timezone-aware datetime to UTC.

    Naive timestamps are rejected because silently assuming a timezone can
    introduce point-in-time leakage around publication and market cutoffs.
    """

    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} must be timezone-aware")
    return value.astimezone(timezone.utc)


def canonical_content_hash(content: str) -> str:
    """Return the stable SHA-256 digest used for exact-content idempotency."""

    if not isinstance(content, str) or not content.strip():
        raise ValueError("content must be a non-empty string")
    return sha256(content.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class EvidenceInput:
    """Input contract for one immutable source-document version."""

    source_id: str
    canonical_uri: str
    title: str
    content: str
    first_published_at: datetime
    last_updated_at: datetime
    retrieved_at: datetime
    available_to_model_at: datetime
    relation: EvidenceRelation = EvidenceRelation.ORIGINAL
    prior_evidence_id: str | None = None
    metadata: Mapping[str, Any] | None = None
    content_hash: str | None = None
    evidence_id: str | None = None

    def __post_init__(self) -> None:
        for name in ("source_id", "canonical_uri", "title"):
            if not str(getattr(self, name)).strip():
                raise ValueError(f"{name} must be non-empty")

        first = require_aware_utc(self.first_published_at, "first_published_at")
        updated = require_aware_utc(self.last_updated_at, "last_updated_at")
        retrieved = require_aware_utc(self.retrieved_at, "retrieved_at")
        available = require_aware_utc(
            self.available_to_model_at, "available_to_model_at"
        )
        if updated < first:
            raise ValueError("last_updated_at cannot precede first_published_at")
        if available < retrieved:
            raise ValueError("available_to_model_at cannot precede retrieved_at")

        relation = EvidenceRelation(self.relation)
        if relation is EvidenceRelation.ORIGINAL and self.prior_evidence_id is not None:
            raise ValueError("original evidence cannot reference prior_evidence_id")
        if relation is not EvidenceRelation.ORIGINAL and not self.prior_evidence_id:
            raise ValueError(f"{relation.value} evidence requires prior_evidence_id")

        digest = self.content_hash or canonical_content_hash(self.content)
        if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest.lower()):
            raise ValueError("content_hash must be a hexadecimal SHA-256 digest")
        if digest.lower() != canonical_content_hash(self.content):
            raise ValueError("content_hash does not match content")

        object.__setattr__(self, "first_published_at", first)
        object.__setattr__(self, "last_updated_at", updated)
        object.__setattr__(self, "retrieved_at", retrieved)
        object.__setattr__(self, "available_to_model_at", available)
        object.__setattr__(self, "relation", relation)
        object.__setattr__(self, "content_hash", digest.lower())


@dataclass(frozen=True, slots=True)
class EvidenceRecord:
    """Persisted immutable evidence record."""

    evidence_id: str
    source_id: str
    canonical_uri: str
    title: str
    content: str
    content_hash: str
    first_published_at: datetime
    last_updated_at: datetime
    retrieved_at: datetime
    available_to_model_at: datetime
    relation: EvidenceRelation
    prior_evidence_id: str | None
    metadata: Mapping[str, Any]
    created_at: datetime


@dataclass(frozen=True, slots=True)
class InsertOutcome:
    """Idempotent insert result."""

    record: EvidenceRecord
    created: bool


@dataclass(frozen=True, slots=True)
class EventInput:
    """Minimal immutable event contract used by the repository layer."""

    event_id: str
    event_type: str
    summary: str
    occurred_at: datetime
    available_to_model_at: datetime
    metadata: Mapping[str, Any] | None = None

    def __post_init__(self) -> None:
        if not self.event_id.strip() or not self.event_type.strip() or not self.summary.strip():
            raise ValueError("event_id, event_type, and summary must be non-empty")
        occurred = require_aware_utc(self.occurred_at, "occurred_at")
        available = require_aware_utc(
            self.available_to_model_at, "available_to_model_at"
        )
        object.__setattr__(self, "occurred_at", occurred)
        object.__setattr__(self, "available_to_model_at", available)


@dataclass(frozen=True, slots=True)
class ClaimInput:
    """Append-only extracted-claim observation."""

    claim_id: str
    event_id: str
    evidence_id: str
    claim_text: str
    status: ClaimStatus
    observed_at: datetime
    available_to_model_at: datetime
    prior_claim_id: str | None = None
    metadata: Mapping[str, Any] | None = None

    def __post_init__(self) -> None:
        for name in ("claim_id", "event_id", "evidence_id", "claim_text"):
            if not str(getattr(self, name)).strip():
                raise ValueError(f"{name} must be non-empty")
        object.__setattr__(self, "status", ClaimStatus(self.status))
        object.__setattr__(
            self, "observed_at", require_aware_utc(self.observed_at, "observed_at")
        )
        object.__setattr__(
            self,
            "available_to_model_at",
            require_aware_utc(self.available_to_model_at, "available_to_model_at"),
        )
