from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
from hashlib import sha256
import json
import re
import unicodedata
from typing import Any, Iterable, Mapping

_HASH_RE = re.compile(r"^[0-9a-f]{64}$")


class EvidenceKind(StrEnum):
    NEWS = "news"
    FILING = "filing"
    TRANSCRIPT = "transcript"
    REGULATORY = "regulatory"
    PATENT = "patent"
    MARKET_DATA = "market_data"
    RESEARCH = "research"
    OTHER = "other"


class ClaimStatus(StrEnum):
    RUMOR = "rumor"
    REPORTED = "reported"
    CORROBORATED = "corroborated"
    CONFIRMED = "confirmed"
    DENIED = "denied"
    SUPERSEDED = "superseded"


class RelationType(StrEnum):
    CORRECTS = "corrects"
    DENIES = "denies"
    CONFIRMS = "confirms"
    SUPERSEDES = "supersedes"
    DUPLICATES = "duplicates"


class ForecastHorizon(StrEnum):
    IMMEDIATE = "1_to_5_trading_days"
    TACTICAL = "1_to_12_weeks"
    FUNDAMENTAL = "1_to_8_quarters"
    STRUCTURAL = "2_to_5_years"


def _required_text(value: str, name: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError(f"{name} must not be empty")
    return value


def ensure_utc(value: datetime, name: str) -> datetime:
    if not isinstance(value, datetime):
        raise TypeError(f"{name} must be a datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    return value.astimezone(timezone.utc)


def format_datetime(value: datetime) -> str:
    value = ensure_utc(value, "value")
    return value.isoformat(timespec="microseconds").replace("+00:00", "Z")


def parse_datetime(value: str) -> datetime:
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    return ensure_utc(datetime.fromisoformat(value), "value")


def canonical_json(value: Mapping[str, Any] | None) -> str:
    payload: Mapping[str, Any] = {} if value is None else value
    if not isinstance(payload, Mapping):
        raise TypeError("metadata must be a mapping")
    try:
        encoded = json.dumps(
            payload,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise ValueError("metadata must contain only finite JSON values") from exc
    decoded = json.loads(encoded)
    if not isinstance(decoded, dict):
        raise ValueError("metadata must encode a JSON object")
    return encoded


def canonicalize_json_text(value: str, name: str) -> str:
    try:
        decoded = json.loads(value)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{name} must be valid JSON") from exc
    if not isinstance(decoded, dict):
        raise ValueError(f"{name} must encode a JSON object")
    return canonical_json(decoded)


def normalize_content(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).split())


def compute_content_hash(title: str, body: str) -> str:
    material = f"{normalize_content(title)}\n\n{normalize_content(body)}"
    return sha256(material.encode("utf-8")).hexdigest()


def _normalize_ids(values: Iterable[str], name: str) -> tuple[str, ...]:
    return tuple(sorted({_required_text(value, name) for value in values}))


@dataclass(frozen=True, slots=True)
class EvidenceRecord:
    evidence_id: str
    source_uri: str
    source_name: str
    title: str
    body: str
    kind: EvidenceKind
    claim_status: ClaimStatus
    content_hash: str
    first_published_at: datetime
    last_updated_at: datetime
    retrieved_at: datetime
    available_to_model_at: datetime
    parent_evidence_id: str | None = None
    metadata_json: str = "{}"

    def __post_init__(self) -> None:
        object.__setattr__(self, "evidence_id", _required_text(self.evidence_id, "evidence_id"))
        object.__setattr__(self, "source_uri", _required_text(self.source_uri, "source_uri"))
        object.__setattr__(self, "source_name", _required_text(self.source_name, "source_name"))
        object.__setattr__(self, "title", self.title.strip())
        object.__setattr__(self, "body", self.body.strip())
        object.__setattr__(self, "kind", EvidenceKind(self.kind))
        object.__setattr__(self, "claim_status", ClaimStatus(self.claim_status))

        content_hash = self.content_hash.lower().strip()
        if not _HASH_RE.fullmatch(content_hash):
            raise ValueError("content_hash must be a lowercase SHA-256 hexadecimal digest")
        object.__setattr__(self, "content_hash", content_hash)

        first = ensure_utc(self.first_published_at, "first_published_at")
        updated = ensure_utc(self.last_updated_at, "last_updated_at")
        retrieved = ensure_utc(self.retrieved_at, "retrieved_at")
        available = ensure_utc(self.available_to_model_at, "available_to_model_at")
        if not first <= updated <= retrieved <= available:
            raise ValueError(
                "timestamps must satisfy first_published_at <= last_updated_at "
                "<= retrieved_at <= available_to_model_at"
            )
        object.__setattr__(self, "first_published_at", first)
        object.__setattr__(self, "last_updated_at", updated)
        object.__setattr__(self, "retrieved_at", retrieved)
        object.__setattr__(self, "available_to_model_at", available)

        if self.parent_evidence_id is not None:
            parent = _required_text(self.parent_evidence_id, "parent_evidence_id")
            if parent == self.evidence_id:
                raise ValueError("evidence cannot be its own parent")
            object.__setattr__(self, "parent_evidence_id", parent)

        object.__setattr__(
            self,
            "metadata_json",
            canonicalize_json_text(self.metadata_json, "metadata_json"),
        )

    @classmethod
    def from_content(
        cls,
        *,
        evidence_id: str,
        source_uri: str,
        source_name: str,
        title: str,
        body: str,
        kind: EvidenceKind,
        claim_status: ClaimStatus,
        first_published_at: datetime,
        last_updated_at: datetime,
        retrieved_at: datetime,
        available_to_model_at: datetime,
        parent_evidence_id: str | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> "EvidenceRecord":
        return cls(
            evidence_id=evidence_id,
            source_uri=source_uri,
            source_name=source_name,
            title=title,
            body=body,
            kind=kind,
            claim_status=claim_status,
            content_hash=compute_content_hash(title, body),
            first_published_at=first_published_at,
            last_updated_at=last_updated_at,
            retrieved_at=retrieved_at,
            available_to_model_at=available_to_model_at,
            parent_evidence_id=parent_evidence_id,
            metadata_json=canonical_json(metadata),
        )


@dataclass(frozen=True, slots=True)
class EvidenceRelationRecord:
    relation_id: str
    from_evidence_id: str
    to_evidence_id: str
    relation_type: RelationType
    created_at: datetime
    available_to_model_at: datetime

    def __post_init__(self) -> None:
        object.__setattr__(self, "relation_id", _required_text(self.relation_id, "relation_id"))
        source = _required_text(self.from_evidence_id, "from_evidence_id")
        target = _required_text(self.to_evidence_id, "to_evidence_id")
        if source == target:
            raise ValueError("an evidence relation must connect two records")
        object.__setattr__(self, "from_evidence_id", source)
        object.__setattr__(self, "to_evidence_id", target)
        object.__setattr__(self, "relation_type", RelationType(self.relation_type))
        created = ensure_utc(self.created_at, "created_at")
        available = ensure_utc(self.available_to_model_at, "available_to_model_at")
        if created > available:
            raise ValueError("created_at must not be later than available_to_model_at")
        object.__setattr__(self, "created_at", created)
        object.__setattr__(self, "available_to_model_at", available)


@dataclass(frozen=True, slots=True)
class EventRecord:
    event_id: str
    event_type: str
    summary: str
    occurred_at: datetime | None
    created_at: datetime
    available_to_model_at: datetime
    metadata_json: str = "{}"

    def __post_init__(self) -> None:
        object.__setattr__(self, "event_id", _required_text(self.event_id, "event_id"))
        object.__setattr__(self, "event_type", _required_text(self.event_type, "event_type"))
        object.__setattr__(self, "summary", _required_text(self.summary, "summary"))
        occurred = None if self.occurred_at is None else ensure_utc(self.occurred_at, "occurred_at")
        created = ensure_utc(self.created_at, "created_at")
        available = ensure_utc(self.available_to_model_at, "available_to_model_at")
        if created > available:
            raise ValueError("created_at must not be later than available_to_model_at")
        object.__setattr__(self, "occurred_at", occurred)
        object.__setattr__(self, "created_at", created)
        object.__setattr__(self, "available_to_model_at", available)
        object.__setattr__(
            self,
            "metadata_json",
            canonicalize_json_text(self.metadata_json, "metadata_json"),
        )


@dataclass(frozen=True, slots=True)
class CausalEdgeRecord:
    edge_id: str
    source_node: str
    target_node: str
    sign: int
    lag_min_days: int
    lag_max_days: int
    prior_probability: float
    posterior_probability: float
    mechanism: str
    falsifiers: tuple[str, ...]
    evidence_ids: tuple[str, ...]
    created_at: datetime
    available_to_model_at: datetime

    def __post_init__(self) -> None:
        object.__setattr__(self, "edge_id", _required_text(self.edge_id, "edge_id"))
        object.__setattr__(self, "source_node", _required_text(self.source_node, "source_node"))
        object.__setattr__(self, "target_node", _required_text(self.target_node, "target_node"))
        object.__setattr__(self, "mechanism", _required_text(self.mechanism, "mechanism"))
        if self.source_node == self.target_node:
            raise ValueError("a causal edge must connect different nodes")
        if self.sign not in {-1, 0, 1}:
            raise ValueError("sign must be -1, 0, or 1")
        if self.lag_min_days < 0 or self.lag_max_days < self.lag_min_days:
            raise ValueError("invalid lag interval")
        for name, probability in (
            ("prior_probability", self.prior_probability),
            ("posterior_probability", self.posterior_probability),
        ):
            if not 0.0 <= probability <= 1.0:
                raise ValueError(f"{name} must be between 0 and 1")
        falsifiers = _normalize_ids(self.falsifiers, "falsifier")
        evidence_ids = _normalize_ids(self.evidence_ids, "evidence_id")
        if not falsifiers:
            raise ValueError("a causal edge requires at least one falsifier")
        if not evidence_ids:
            raise ValueError("a causal edge requires supporting evidence")
        object.__setattr__(self, "falsifiers", falsifiers)
        object.__setattr__(self, "evidence_ids", evidence_ids)
        created = ensure_utc(self.created_at, "created_at")
        available = ensure_utc(self.available_to_model_at, "available_to_model_at")
        if created > available:
            raise ValueError("created_at must not be later than available_to_model_at")
        object.__setattr__(self, "created_at", created)
        object.__setattr__(self, "available_to_model_at", available)


@dataclass(frozen=True, slots=True)
class ForecastRecord:
    forecast_id: str
    event_id: str
    horizon: ForecastHorizon
    as_of: datetime
    thesis: str
    outcome_definition: str
    probability: float
    evidence_ids: tuple[str, ...]
    created_at: datetime
    available_to_model_at: datetime

    def __post_init__(self) -> None:
        object.__setattr__(self, "forecast_id", _required_text(self.forecast_id, "forecast_id"))
        object.__setattr__(self, "event_id", _required_text(self.event_id, "event_id"))
        object.__setattr__(self, "horizon", ForecastHorizon(self.horizon))
        object.__setattr__(self, "thesis", _required_text(self.thesis, "thesis"))
        object.__setattr__(
            self,
            "outcome_definition",
            _required_text(self.outcome_definition, "outcome_definition"),
        )
        if not 0.0 <= self.probability <= 1.0:
            raise ValueError("probability must be between 0 and 1")
        evidence_ids = _normalize_ids(self.evidence_ids, "evidence_id")
        if not evidence_ids:
            raise ValueError("a forecast requires supporting evidence")
        object.__setattr__(self, "evidence_ids", evidence_ids)
        as_of = ensure_utc(self.as_of, "as_of")
        created = ensure_utc(self.created_at, "created_at")
        available = ensure_utc(self.available_to_model_at, "available_to_model_at")
        if not as_of <= created <= available:
            raise ValueError("timestamps must satisfy as_of <= created_at <= available_to_model_at")
        object.__setattr__(self, "as_of", as_of)
        object.__setattr__(self, "created_at", created)
        object.__setattr__(self, "available_to_model_at", available)


@dataclass(frozen=True, slots=True)
class ScenarioRecord:
    scenario_id: str
    forecast_id: str
    name: str
    probability: float
    assumptions_json: str
    outcomes_json: str
    evidence_ids: tuple[str, ...]
    created_at: datetime
    available_to_model_at: datetime

    def __post_init__(self) -> None:
        object.__setattr__(self, "scenario_id", _required_text(self.scenario_id, "scenario_id"))
        object.__setattr__(self, "forecast_id", _required_text(self.forecast_id, "forecast_id"))
        object.__setattr__(self, "name", _required_text(self.name, "name"))
        if not 0.0 <= self.probability <= 1.0:
            raise ValueError("probability must be between 0 and 1")
        object.__setattr__(
            self,
            "assumptions_json",
            canonicalize_json_text(self.assumptions_json, "assumptions_json"),
        )
        object.__setattr__(
            self,
            "outcomes_json",
            canonicalize_json_text(self.outcomes_json, "outcomes_json"),
        )
        object.__setattr__(self, "evidence_ids", _normalize_ids(self.evidence_ids, "evidence_id"))
        created = ensure_utc(self.created_at, "created_at")
        available = ensure_utc(self.available_to_model_at, "available_to_model_at")
        if created > available:
            raise ValueError("created_at must not be later than available_to_model_at")
        object.__setattr__(self, "created_at", created)
        object.__setattr__(self, "available_to_model_at", available)
