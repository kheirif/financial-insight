from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from hashlib import sha256
import json
from typing import Iterable


class EvidenceStatus(str, Enum):
    RUMOR = "rumor"
    REPORTED = "reported"
    CORROBORATED = "corroborated"
    CONFIRMED = "confirmed"
    DENIED = "denied"
    SUPERSEDED = "superseded"


class SourceTier(str, Enum):
    PRIMARY = "primary"
    HIGH_TRUST_NEWS = "high_trust_news"
    SPECIALIST = "specialist"
    AGGREGATOR = "aggregator"
    SOCIAL = "social"


class SourceType(str, Enum):
    SEC_FILING = "sec_filing"
    COMPANY_IR = "company_ir"
    REGULATOR = "regulator"
    GOVERNMENT = "government"
    NEWS_PROVIDER = "news_provider"
    SPECIALIST = "specialist"
    AGGREGATOR = "aggregator"
    SOCIAL = "social"


class LicenseClass(str, Enum):
    PUBLIC_DOMAIN = "public_domain"
    OPEN_LICENSE = "open_license"
    LICENSED = "licensed"
    PERMISSION_REQUIRED = "permission_required"
    SYNTHETIC = "synthetic"


class SourceUse(str, Enum):
    RAW_STORAGE = "raw_storage"
    INTERNAL_RESEARCH = "internal_research"
    REDISTRIBUTION = "redistribution"


class Horizon(str, Enum):
    MARKET_1D_5D = "market_1d_5d"
    TACTICAL_1W_12W = "tactical_1w_12w"
    FUNDAMENTAL_1Q_8Q = "fundamental_1q_8q"
    STRUCTURAL_2Y_5Y = "structural_2y_5y"


class LineageRelation(str, Enum):
    UPDATE = "update"
    CORRECTION = "correction"
    DENIAL = "denial"
    CONFIRMATION = "confirmation"
    SUPERSESSION = "supersession"
    REFINEMENT = "refinement"
    TRANSLATION = "translation"
    SYNDICATION = "syndication"


def _require_text(name: str, value: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} is required")


def _require_probability(name: str, value: float) -> None:
    if not 0.0 <= value <= 1.0:
        raise ValueError(f"{name} must be between 0 and 1; received {value}")


def _canonical_float(value: float) -> float:
    """Match SQLite REAL values, including its loss of negative zero."""
    converted = float(value)
    return 0.0 if converted == 0.0 else converted


def _normalize_float_fields(record: object, *names: str) -> None:
    for name in names:
        object.__setattr__(record, name, _canonical_float(getattr(record, name)))


def _require_aware(name: str, value: datetime) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _require_unique_text_tuple(
    name: str, values: tuple[str, ...], *, allow_empty: bool = False
) -> None:
    if not allow_empty and not values:
        raise ValueError(f"{name} requires at least one value")
    if any(not isinstance(value, str) or not value.strip() for value in values):
        raise ValueError(f"{name} values must be non-empty strings")
    if len(set(values)) != len(values):
        raise ValueError(f"{name} values must be unique")


def _require_parent_relation(
    *,
    parent_name: str,
    parent_id: str | None,
    relation: LineageRelation | None,
    own_id: str,
) -> None:
    if (parent_id is None) != (relation is None):
        raise ValueError(f"{parent_name} and lineage_relation must be supplied together")
    if parent_id is not None:
        _require_text(parent_name, parent_id)
        if parent_id == own_id:
            raise ValueError(f"{parent_name} cannot reference the record itself")


def _require_analysis_timestamps(
    *, generated_at: datetime, information_cutoff: datetime
) -> None:
    _require_aware("generated_at", generated_at)
    _require_aware("information_cutoff", information_cutoff)
    if information_cutoff > generated_at:
        raise ValueError("information_cutoff cannot be after generated_at")


def _contract_datetime_utc(name: str, value: datetime) -> datetime:
    if not isinstance(value, datetime):
        raise ValueError(f"{name} must be a timezone-aware datetime")
    _require_aware(name, value)
    # Same-zone datetime comparisons ignore DST fold. Compare actual instants.
    return value.astimezone(timezone.utc)


def _canonical_source_uses(
    name: str, values: tuple[SourceUse, ...]
) -> tuple[SourceUse, ...]:
    if not isinstance(values, tuple) or any(
        not isinstance(value, SourceUse) for value in values
    ):
        raise ValueError(f"{name} must be a tuple of SourceUse values")
    if len(set(values)) != len(values):
        raise ValueError(f"{name} values must be unique")
    return tuple(sorted(values, key=lambda value: value.value))


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"metadata_json cannot contain non-JSON constant {value}")


@dataclass(frozen=True, slots=True)
class SourceDefinition:
    """One immutable source-policy version; declarations do not grant permissions.

    Active dates describe a half-open effective window. Retrieval and model
    availability describe when this policy version became known, independently
    of that window. Registry lookups and permission enforcement are separate.
    """

    source_id: str
    source_version_id: str
    source_name: str
    source_tier: SourceTier
    source_type: SourceType
    is_primary: bool
    license_class: LicenseClass
    allowed_uses: tuple[SourceUse, ...]
    license_reference: str
    redistribution_constraints: str
    cadence: str
    active_from: datetime
    retrieved_at: datetime
    available_to_model_at: datetime
    enabled: bool
    canonical_domain: str | None = None
    provider: str | None = None
    active_until: datetime | None = None
    supersedes_source_version_id: str | None = None

    def __post_init__(self) -> None:
        for name in (
            "source_id", "source_version_id", "source_name", "license_reference",
            "redistribution_constraints", "cadence",
        ):
            _require_text(name, getattr(self, name))
        for name, enum_type in (
            ("source_tier", SourceTier),
            ("source_type", SourceType),
            ("license_class", LicenseClass),
        ):
            if not isinstance(getattr(self, name), enum_type):
                raise ValueError(f"{name} must be a {enum_type.__name__}")
        for name in ("is_primary", "enabled"):
            if not isinstance(getattr(self, name), bool):
                raise ValueError(f"{name} must be a bool")
        if self.is_primary != (self.source_tier is SourceTier.PRIMARY):
            raise ValueError("is_primary must agree with source_tier primary")
        object.__setattr__(
            self, "allowed_uses", _canonical_source_uses("allowed_uses", self.allowed_uses)
        )
        for name in ("canonical_domain", "provider", "supersedes_source_version_id"):
            value = getattr(self, name)
            if value is not None:
                _require_text(name, value)
        if self.canonical_domain is None and self.provider is None:
            raise ValueError("canonical_domain or provider is required")
        if self.supersedes_source_version_id == self.source_version_id:
            raise ValueError("supersedes_source_version_id cannot reference itself")
        for name in ("active_from", "retrieved_at", "available_to_model_at"):
            object.__setattr__(self, name, _contract_datetime_utc(name, getattr(self, name)))
        if self.available_to_model_at < self.retrieved_at:
            raise ValueError("available_to_model_at cannot precede retrieved_at")
        if self.active_until is not None:
            object.__setattr__(
                self, "active_until", _contract_datetime_utc("active_until", self.active_until)
            )
            if self.active_until <= self.active_from:
                raise ValueError("active_until must be after active_from")


@dataclass(frozen=True, slots=True)
class IngestionEnvelope:
    """Already-retrieved UTF-8 text and adapter provenance, before persistence.

    Source IDs pin the policy to be checked by a future ingestion service.
    Requested uses express intent, not permission. No content is rewritten or
    hashed here; the ingestion service will hash and persist approved content.
    """

    evidence_id: str
    source_id: str
    source_version_id: str
    document_family_id: str
    evidence_status: EvidenceStatus
    title: str
    raw_content: str
    first_published_at: datetime
    retrieved_at: datetime
    available_to_model_at: datetime
    adapter_name: str
    adapter_version: str
    requested_uses: tuple[SourceUse, ...]
    last_updated_at: datetime | None = None
    canonical_url: str | None = None
    provider_record_id: str | None = None
    parent_evidence_id: str | None = None
    lineage_relation: LineageRelation | None = None
    language: str = "en"
    metadata_json: str = "{}"

    def __post_init__(self) -> None:
        for name in (
            "evidence_id", "source_id", "source_version_id", "document_family_id",
            "title", "raw_content", "adapter_name", "adapter_version", "language",
            "metadata_json",
        ):
            _require_text(name, getattr(self, name))
        try:
            self.raw_content.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ValueError("raw_content must be valid UTF-8 text") from exc
        if not isinstance(self.evidence_status, EvidenceStatus):
            raise ValueError("evidence_status must be an EvidenceStatus")
        if self.lineage_relation is not None and not isinstance(
            self.lineage_relation, LineageRelation
        ):
            raise ValueError("lineage_relation must be a LineageRelation")
        object.__setattr__(
            self, "requested_uses",
            _canonical_source_uses("requested_uses", self.requested_uses),
        )
        if SourceUse.RAW_STORAGE not in self.requested_uses:
            raise ValueError("requested_uses must include raw_storage")
        for name in ("canonical_url", "provider_record_id"):
            value = getattr(self, name)
            if value is not None:
                _require_text(name, value)
        if self.canonical_url is None and self.provider_record_id is None:
            raise ValueError("canonical_url or provider_record_id is required")
        for name in ("first_published_at", "retrieved_at", "available_to_model_at"):
            object.__setattr__(self, name, _contract_datetime_utc(name, getattr(self, name)))
        if self.retrieved_at < self.first_published_at:
            raise ValueError("retrieved_at cannot precede first_published_at")
        if self.available_to_model_at < self.retrieved_at:
            raise ValueError("available_to_model_at cannot precede retrieved_at")
        if self.last_updated_at is not None:
            object.__setattr__(
                self, "last_updated_at",
                _contract_datetime_utc("last_updated_at", self.last_updated_at),
            )
            if self.last_updated_at < self.first_published_at:
                raise ValueError("last_updated_at cannot precede first_published_at")
            if self.last_updated_at > self.retrieved_at:
                raise ValueError("last_updated_at cannot be after retrieved_at")
        _require_parent_relation(
            parent_name="parent_evidence_id",
            parent_id=self.parent_evidence_id,
            relation=self.lineage_relation,
            own_id=self.evidence_id,
        )
        if self.evidence_status is EvidenceStatus.DENIED and (
            self.parent_evidence_id is None
            or self.lineage_relation is not LineageRelation.DENIAL
        ):
            raise ValueError("denied evidence must be linked to the denied evidence")
        if self.lineage_relation is LineageRelation.DENIAL and (
            self.evidence_status is not EvidenceStatus.DENIED
        ):
            raise ValueError("denial lineage requires denied evidence status")
        try:
            metadata = json.loads(self.metadata_json, parse_constant=_reject_json_constant)
        except json.JSONDecodeError as exc:
            raise ValueError("metadata_json must be valid JSON") from exc
        if not isinstance(metadata, dict):
            raise ValueError("metadata_json must encode a JSON object")


@dataclass(frozen=True, slots=True)
class EvidenceRecord:
    """An immutable, point-in-time source document or source version."""

    evidence_id: str
    document_family_id: str
    source_name: str
    source_tier: SourceTier
    evidence_status: EvidenceStatus
    title: str
    raw_content: str
    content_hash: str
    first_published_at: datetime
    retrieved_at: datetime
    available_to_model_at: datetime
    last_updated_at: datetime | None = None
    canonical_url: str | None = None
    provider_record_id: str | None = None
    parent_evidence_id: str | None = None
    lineage_relation: LineageRelation | None = None
    language: str = "en"
    metadata_json: str = "{}"

    def __post_init__(self) -> None:
        for name, value in (
            ("evidence_id", self.evidence_id),
            ("document_family_id", self.document_family_id),
            ("source_name", self.source_name),
            ("title", self.title),
            ("raw_content", self.raw_content),
            ("language", self.language),
        ):
            _require_text(name, value)
        if not isinstance(self.source_tier, SourceTier):
            raise ValueError("source_tier must be a SourceTier")
        if not isinstance(self.evidence_status, EvidenceStatus):
            raise ValueError("evidence_status must be an EvidenceStatus")
        if self.lineage_relation is not None and not isinstance(
            self.lineage_relation, LineageRelation
        ):
            raise ValueError("lineage_relation must be a LineageRelation")

        expected_hash = self.sha256(self.raw_content)
        if self.content_hash.lower() != expected_hash:
            raise ValueError("content_hash must be the SHA-256 hash of raw_content")
        object.__setattr__(self, "content_hash", expected_hash)

        for name, value in (
            ("first_published_at", self.first_published_at),
            ("retrieved_at", self.retrieved_at),
            ("available_to_model_at", self.available_to_model_at),
        ):
            _require_aware(name, value)
        if self.retrieved_at < self.first_published_at:
            raise ValueError("retrieved_at cannot precede first_published_at")
        if self.available_to_model_at < self.retrieved_at:
            raise ValueError("available_to_model_at cannot precede retrieved_at")
        if self.last_updated_at is not None:
            _require_aware("last_updated_at", self.last_updated_at)
            if self.last_updated_at < self.first_published_at:
                raise ValueError("last_updated_at cannot precede first_published_at")
            if self.last_updated_at > self.retrieved_at:
                raise ValueError("last_updated_at cannot be after retrieved_at")

        _require_parent_relation(
            parent_name="parent_evidence_id",
            parent_id=self.parent_evidence_id,
            relation=self.lineage_relation,
            own_id=self.evidence_id,
        )
        if self.evidence_status is EvidenceStatus.DENIED and (
            self.parent_evidence_id is None
            or self.lineage_relation is not LineageRelation.DENIAL
        ):
            raise ValueError("denied evidence must be linked to the denied evidence")
        if self.lineage_relation is LineageRelation.DENIAL and (
            self.evidence_status is not EvidenceStatus.DENIED
        ):
            raise ValueError("denial lineage requires denied evidence status")

        if self.canonical_url is not None:
            _require_text("canonical_url", self.canonical_url)
        if self.provider_record_id is not None:
            _require_text("provider_record_id", self.provider_record_id)
        try:
            metadata = json.loads(self.metadata_json)
        except json.JSONDecodeError as exc:
            raise ValueError("metadata_json must be valid JSON") from exc
        if not isinstance(metadata, dict):
            raise ValueError("metadata_json must encode a JSON object")

    @staticmethod
    def sha256(raw_content: str) -> str:
        return sha256(raw_content.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class Event:
    event_id: str
    title: str
    first_published_at: datetime
    available_to_model_at: datetime
    source_name: str
    source_tier: SourceTier
    evidence_status: EvidenceStatus
    event_type: str
    summary: str
    entities: tuple[str, ...]
    evidence_ids: tuple[str, ...]
    novelty_score: float
    surprise_score: float
    magnitude_score: float
    confidence: float
    last_updated_at: datetime | None = None
    retrieved_at: datetime | None = None
    parent_event_id: str | None = None
    lineage_relation: LineageRelation | None = None
    tags: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        for name, value in (
            ("event_id", self.event_id),
            ("title", self.title),
            ("source_name", self.source_name),
            ("event_type", self.event_type),
            ("summary", self.summary),
        ):
            _require_text(name, value)
        if not isinstance(self.source_tier, SourceTier):
            raise ValueError("source_tier must be a SourceTier")
        if not isinstance(self.evidence_status, EvidenceStatus):
            raise ValueError("evidence_status must be an EvidenceStatus")
        if self.lineage_relation is not None and not isinstance(
            self.lineage_relation, LineageRelation
        ):
            raise ValueError("lineage_relation must be a LineageRelation")

        _require_unique_text_tuple("entities", self.entities)
        _require_unique_text_tuple("evidence_ids", self.evidence_ids)
        _require_unique_text_tuple("tags", self.tags, allow_empty=True)
        _require_aware("first_published_at", self.first_published_at)
        _require_aware("available_to_model_at", self.available_to_model_at)
        if self.last_updated_at is not None:
            _require_aware("last_updated_at", self.last_updated_at)
            if self.last_updated_at < self.first_published_at:
                raise ValueError("last_updated_at cannot precede first_published_at")
        if self.retrieved_at is not None:
            _require_aware("retrieved_at", self.retrieved_at)
            if self.retrieved_at < self.first_published_at:
                raise ValueError("retrieved_at cannot precede first_published_at")
            if self.last_updated_at is not None and self.last_updated_at > self.retrieved_at:
                raise ValueError("last_updated_at cannot be after retrieved_at")
            if self.available_to_model_at < self.retrieved_at:
                raise ValueError("available_to_model_at cannot precede retrieved_at")
        elif self.available_to_model_at < self.first_published_at:
            raise ValueError("available_to_model_at cannot precede first_published_at")

        _require_parent_relation(
            parent_name="parent_event_id",
            parent_id=self.parent_event_id,
            relation=self.lineage_relation,
            own_id=self.event_id,
        )
        if self.evidence_status is EvidenceStatus.DENIED and (
            self.parent_event_id is None
            or self.lineage_relation is not LineageRelation.DENIAL
        ):
            raise ValueError("denied events must be linked to the denied event")
        if self.lineage_relation is LineageRelation.DENIAL and (
            self.evidence_status is not EvidenceStatus.DENIED
        ):
            raise ValueError("denial lineage requires denied event status")

        _require_probability("novelty_score", self.novelty_score)
        if not -1.0 <= self.surprise_score <= 1.0:
            raise ValueError("surprise_score must be between -1 and 1")
        _require_probability("magnitude_score", self.magnitude_score)
        _require_probability("confidence", self.confidence)
        _normalize_float_fields(
            self, "novelty_score", "surprise_score", "magnitude_score", "confidence"
        )


@dataclass(frozen=True, slots=True)
class CausalEdge:
    edge_id: str
    event_id: str
    source_node: str
    target_node: str
    sign: int
    lag_min_days: int
    lag_max_days: int
    prior_probability: float
    posterior_probability: float
    strength_mean: float
    strength_std: float
    evidence_ids: tuple[str, ...]
    falsifiers: tuple[str, ...]
    mechanism: str
    generated_at: datetime
    information_cutoff: datetime
    model_version: str
    data_snapshot_id: str

    def __post_init__(self) -> None:
        for name, value in (
            ("edge_id", self.edge_id),
            ("event_id", self.event_id),
            ("source_node", self.source_node),
            ("target_node", self.target_node),
            ("mechanism", self.mechanism),
            ("model_version", self.model_version),
            ("data_snapshot_id", self.data_snapshot_id),
        ):
            _require_text(name, value)
        if self.source_node == self.target_node:
            raise ValueError("a causal edge cannot point to the same node")
        if self.sign not in (-1, 0, 1):
            raise ValueError("sign must be -1, 0, or 1")
        if self.lag_min_days < 0 or self.lag_max_days < self.lag_min_days:
            raise ValueError("invalid lag interval")
        _require_probability("prior_probability", self.prior_probability)
        _require_probability("posterior_probability", self.posterior_probability)
        if self.strength_std < 0:
            raise ValueError("strength_std cannot be negative")
        _require_unique_text_tuple("evidence_ids", self.evidence_ids)
        _require_unique_text_tuple("falsifiers", self.falsifiers)
        _require_analysis_timestamps(
            generated_at=self.generated_at,
            information_cutoff=self.information_cutoff,
        )
        _normalize_float_fields(
            self,
            "prior_probability",
            "posterior_probability",
            "strength_mean",
            "strength_std",
        )


@dataclass(frozen=True, slots=True)
class Scenario:
    scenario_id: str
    scenario_set_id: str
    event_id: str
    horizon: Horizon
    name: str
    probability: float
    ordinal: int
    generated_at: datetime
    information_cutoff: datetime
    assumptions: tuple[str, ...]
    evidence_ids: tuple[str, ...]
    model_version: str
    data_snapshot_id: str

    def __post_init__(self) -> None:
        for name, value in (
            ("scenario_id", self.scenario_id),
            ("scenario_set_id", self.scenario_set_id),
            ("event_id", self.event_id),
            ("name", self.name),
            ("model_version", self.model_version),
            ("data_snapshot_id", self.data_snapshot_id),
        ):
            _require_text(name, value)
        if not isinstance(self.horizon, Horizon):
            raise ValueError("horizon must be a Horizon")
        _require_probability("probability", self.probability)
        if self.ordinal < 0:
            raise ValueError("ordinal must be non-negative")
        _require_unique_text_tuple("assumptions", self.assumptions)
        _require_unique_text_tuple("evidence_ids", self.evidence_ids)
        _require_analysis_timestamps(
            generated_at=self.generated_at,
            information_cutoff=self.information_cutoff,
        )
        _normalize_float_fields(self, "probability")


@dataclass(frozen=True, slots=True)
class Forecast:
    forecast_id: str
    event_id: str
    scenario_id: str
    ticker: str
    horizon: Horizon
    generated_at: datetime
    information_cutoff: datetime
    scenario_name: str
    scenario_probability: float
    revenue_delta_pct: tuple[float, float]
    eps_delta_pct: tuple[float, float]
    fair_value_delta_pct: tuple[float, float]
    expected_return_pct: tuple[float, float]
    confidence: float
    priced_in_estimate: float
    evidence_ids: tuple[str, ...]
    monitoring_triggers: tuple[str, ...]
    model_version: str
    data_snapshot_id: str

    def __post_init__(self) -> None:
        for name, value in (
            ("forecast_id", self.forecast_id),
            ("event_id", self.event_id),
            ("scenario_id", self.scenario_id),
            ("ticker", self.ticker),
            ("scenario_name", self.scenario_name),
            ("model_version", self.model_version),
            ("data_snapshot_id", self.data_snapshot_id),
        ):
            _require_text(name, value)
        if not isinstance(self.horizon, Horizon):
            raise ValueError("horizon must be a Horizon")
        _require_analysis_timestamps(
            generated_at=self.generated_at,
            information_cutoff=self.information_cutoff,
        )
        _require_probability("scenario_probability", self.scenario_probability)
        _require_probability("confidence", self.confidence)
        _require_probability("priced_in_estimate", self.priced_in_estimate)
        for name, bounds in (
            ("revenue_delta_pct", self.revenue_delta_pct),
            ("eps_delta_pct", self.eps_delta_pct),
            ("fair_value_delta_pct", self.fair_value_delta_pct),
            ("expected_return_pct", self.expected_return_pct),
        ):
            if len(bounds) != 2 or bounds[0] > bounds[1]:
                raise ValueError(f"{name} must be an ordered (low, high) pair")
            object.__setattr__(
                self, name, (_canonical_float(bounds[0]), _canonical_float(bounds[1]))
            )
        _require_unique_text_tuple("evidence_ids", self.evidence_ids)
        _require_unique_text_tuple("monitoring_triggers", self.monitoring_triggers)
        _normalize_float_fields(
            self, "scenario_probability", "confidence", "priced_in_estimate"
        )


def assert_scenario_probabilities_sum_to_one(
    scenarios: Iterable[Scenario], *, tolerance: float = 1e-9
) -> None:
    items = tuple(scenarios)
    if not items:
        raise ValueError("at least one scenario is required")
    set_ids = {item.scenario_set_id for item in items}
    if len(set_ids) != 1:
        raise ValueError("all scenarios must belong to one scenario set")
    scenario_ids = [item.scenario_id for item in items]
    if len(set(scenario_ids)) != len(scenario_ids):
        raise ValueError("scenario IDs must be unique within a set")
    names = [item.name for item in items]
    if len(set(names)) != len(names):
        raise ValueError("scenario names must be unique within a set")
    ordinals = sorted(item.ordinal for item in items)
    if ordinals != list(range(len(items))):
        raise ValueError("scenario ordinals must be unique and contiguous from zero")
    total = sum(item.probability for item in items)
    if abs(total - 1.0) > tolerance:
        raise ValueError(f"scenario probabilities must sum to 1; received {total}")
