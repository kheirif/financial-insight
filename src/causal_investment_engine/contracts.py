from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
import hashlib
import json
from math import isclose
from typing import Any, Mapping
from uuid import uuid4


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def ensure_utc(value: datetime, field_name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} must be timezone-aware")
    return value.astimezone(timezone.utc)


def canonical_json(value: Any) -> str:
    def default(item: Any) -> Any:
        if isinstance(item, datetime):
            return ensure_utc(item, "datetime").isoformat()
        if isinstance(item, StrEnum):
            return item.value
        if hasattr(item, "__dataclass_fields__"):
            return asdict(item)
        raise TypeError(f"Unsupported value: {type(item)!r}")

    return json.dumps(
        value,
        default=default,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class EvidenceStatus(StrEnum):
    RUMOR = "rumor"
    REPORTED = "reported"
    CORROBORATED = "corroborated"
    CONFIRMED = "confirmed"
    DENIED = "denied"
    SUPERSEDED = "superseded"


class EvidenceRelation(StrEnum):
    CORRECTS = "corrects"
    CONFIRMS = "confirms"
    DENIES = "denies"
    SUPERSEDES = "supersedes"


@dataclass(frozen=True, slots=True)
class EvidenceRecord:
    source_uri: str
    title: str
    body: str
    source_type: str
    status: EvidenceStatus
    first_published_at: datetime
    last_updated_at: datetime
    retrieved_at: datetime
    available_to_model_at: datetime
    evidence_id: str = field(default_factory=lambda: str(uuid4()))
    content_sha256: str = ""

    def __post_init__(self) -> None:
        for name in (
            "first_published_at",
            "last_updated_at",
            "retrieved_at",
            "available_to_model_at",
        ):
            object.__setattr__(self, name, ensure_utc(getattr(self, name), name))
        if not self.source_uri.strip():
            raise ValueError("source_uri is required")
        if not self.title.strip() or not self.body.strip():
            raise ValueError("title and body are required")
        if not (
            self.first_published_at
            <= self.last_updated_at
            <= self.retrieved_at
            <= self.available_to_model_at
        ):
            raise ValueError(
                "timestamps must satisfy publication <= update <= retrieval "
                "<= model availability"
            )
        computed = sha256_text(
            canonical_json(
                {
                    "source_uri": self.source_uri.strip(),
                    "title": self.title.strip(),
                    "body": self.body.strip(),
                    "last_updated_at": self.last_updated_at,
                }
            )
        )
        if self.content_sha256 and self.content_sha256 != computed:
            raise ValueError("content_sha256 does not match canonical content")
        object.__setattr__(self, "content_sha256", computed)


@dataclass(frozen=True, slots=True)
class EvidenceLink:
    source_evidence_id: str
    target_evidence_id: str
    relation: EvidenceRelation
    rationale: str
    created_at: datetime
    link_id: str = field(default_factory=lambda: str(uuid4()))

    def __post_init__(self) -> None:
        object.__setattr__(self, "created_at", ensure_utc(self.created_at, "created_at"))
        if self.source_evidence_id == self.target_evidence_id:
            raise ValueError("an evidence record cannot link to itself")
        if not self.rationale.strip():
            raise ValueError("rationale is required")


@dataclass(frozen=True, slots=True)
class Event:
    event_type: str
    summary: str
    occurred_at: datetime
    detected_at: datetime
    as_of: datetime
    evidence_ids: tuple[str, ...]
    event_id: str = field(default_factory=lambda: str(uuid4()))

    def __post_init__(self) -> None:
        for name in ("occurred_at", "detected_at", "as_of"):
            object.__setattr__(self, name, ensure_utc(getattr(self, name), name))
        object.__setattr__(self, "evidence_ids", tuple(self.evidence_ids))
        if self.detected_at > self.as_of:
            raise ValueError("detected_at cannot be after as_of")
        if not self.evidence_ids:
            raise ValueError("event must reference evidence")


@dataclass(frozen=True, slots=True)
class CausalEdge:
    source_node: str
    target_node: str
    mechanism: str
    sign: int
    lag_min_days: int
    lag_max_days: int
    prior_probability: float
    posterior_probability: float
    as_of: datetime
    evidence_ids: tuple[str, ...]
    falsifiers: tuple[str, ...]
    edge_id: str = field(default_factory=lambda: str(uuid4()))

    def __post_init__(self) -> None:
        object.__setattr__(self, "as_of", ensure_utc(self.as_of, "as_of"))
        object.__setattr__(self, "evidence_ids", tuple(self.evidence_ids))
        object.__setattr__(self, "falsifiers", tuple(self.falsifiers))
        if self.sign not in (-1, 0, 1):
            raise ValueError("sign must be -1, 0, or 1")
        if self.lag_min_days < 0 or self.lag_max_days < self.lag_min_days:
            raise ValueError("invalid lag range")
        for name in ("prior_probability", "posterior_probability"):
            value = getattr(self, name)
            if not 0.0 <= value <= 1.0:
                raise ValueError(f"{name} must be between 0 and 1")
        if not self.evidence_ids:
            raise ValueError("causal edge must reference evidence")
        if not self.falsifiers:
            raise ValueError("causal edge must define at least one falsifier")
        if not self.mechanism.strip():
            raise ValueError("mechanism is required")


@dataclass(frozen=True, slots=True)
class Scenario:
    name: str
    probability: float
    assumptions: tuple[str, ...]
    expected_change: float

    def __post_init__(self) -> None:
        object.__setattr__(self, "assumptions", tuple(self.assumptions))
        if not 0.0 <= self.probability <= 1.0:
            raise ValueError("scenario probability must be between 0 and 1")
        if not self.name.strip():
            raise ValueError("scenario name is required")


@dataclass(frozen=True, slots=True)
class ScenarioSet:
    subject: str
    as_of: datetime
    scenarios: tuple[Scenario, ...]
    evidence_ids: tuple[str, ...]
    scenario_set_id: str = field(default_factory=lambda: str(uuid4()))

    def __post_init__(self) -> None:
        object.__setattr__(self, "as_of", ensure_utc(self.as_of, "as_of"))
        object.__setattr__(self, "scenarios", tuple(self.scenarios))
        object.__setattr__(self, "evidence_ids", tuple(self.evidence_ids))
        if not self.scenarios:
            raise ValueError("scenario set cannot be empty")
        if not isclose(sum(s.probability for s in self.scenarios), 1.0, abs_tol=1e-9):
            raise ValueError("scenario probabilities must sum to 1")
        if not self.evidence_ids:
            raise ValueError("scenario set must reference evidence")


@dataclass(frozen=True, slots=True)
class Forecast:
    subject: str
    target_metric: str
    horizon_days: int
    expected_change: float
    confidence: float
    generated_at: datetime
    as_of: datetime
    evidence_ids: tuple[str, ...]
    scenario_set_id: str | None = None
    forecast_id: str = field(default_factory=lambda: str(uuid4()))

    def __post_init__(self) -> None:
        for name in ("generated_at", "as_of"):
            object.__setattr__(self, name, ensure_utc(getattr(self, name), name))
        object.__setattr__(self, "evidence_ids", tuple(self.evidence_ids))
        if self.horizon_days <= 0:
            raise ValueError("horizon_days must be positive")
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError("confidence must be between 0 and 1")
        if self.as_of > self.generated_at:
            raise ValueError("as_of cannot be after generated_at")
        if not self.evidence_ids:
            raise ValueError("forecast must reference evidence")


def to_payload(value: Any) -> Mapping[str, Any]:
    return json.loads(canonical_json(value))
