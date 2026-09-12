"""Immutable supplied claims; citation validation does not establish truth."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import json
from typing import TYPE_CHECKING, Any

from .contracts import EvidenceStatus, LineageRelation, _contract_datetime_utc

if TYPE_CHECKING:
    from .repository import AppendResult, SQLiteResearchRepository


def _text(name: str, value: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError(f"{name} must be valid UTF-8 text") from exc


@dataclass(frozen=True, slots=True)
class EvidenceSpan:
    """Exact, zero-based Unicode code-point slice [start, end) of raw evidence."""

    evidence_id: str
    start: int
    end: int
    quote: str

    def __post_init__(self) -> None:
        _text("evidence_id", self.evidence_id)
        _text("quote", self.quote)
        if type(self.start) is not int or type(self.end) is not int:
            raise ValueError("span offsets must be integers, not booleans or floats")
        if self.start < 0 or self.end <= self.start:
            raise ValueError("span requires 0 <= start < end")
        if len(self.quote) != self.end - self.start:
            raise ValueError("quote length must equal end - start in code points")


_CLAIM_RELATIONS = frozenset((
    LineageRelation.UPDATE,
    LineageRelation.CORRECTION,
    LineageRelation.DENIAL,
    LineageRelation.CONFIRMATION,
    LineageRelation.SUPERSESSION,
    LineageRelation.REFINEMENT,
))


@dataclass(frozen=True, slots=True)
class StructuredClaim:
    """A supplied extraction, not a verified event or causal conclusion.

    The type, statement, and status are caller declarations. Evidence spans
    prove citation locations only. Corrections append a new record; lineage
    never changes an earlier claim or its visibility.
    """

    claim_id: str
    claim_family_id: str
    claim_type: str
    statement: str
    status: EvidenceStatus
    spans: tuple[EvidenceSpan, ...]
    information_cutoff: datetime
    generated_at: datetime
    available_to_model_at: datetime
    extractor_version: str
    model_version: str
    prompt_version: str
    ontology_version: str
    data_snapshot_id: str
    parent_claim_id: str | None = None
    lineage_relation: LineageRelation | None = None

    def __post_init__(self) -> None:
        for name in (
            "claim_id", "claim_family_id", "claim_type", "statement",
            "extractor_version", "model_version", "prompt_version",
            "ontology_version", "data_snapshot_id",
        ):
            _text(name, getattr(self, name))
        if not isinstance(self.status, EvidenceStatus):
            raise ValueError("status must be an EvidenceStatus")
        if not isinstance(self.spans, tuple) or not self.spans or any(
            not isinstance(span, EvidenceSpan) for span in self.spans
        ):
            raise ValueError("spans must be a non-empty tuple of EvidenceSpan values")
        if len(set(self.spans)) != len(self.spans):
            raise ValueError("spans must be unique")
        for name in ("information_cutoff", "generated_at", "available_to_model_at"):
            object.__setattr__(self, name, _contract_datetime_utc(name, getattr(self, name)))
        if self.information_cutoff > self.generated_at:
            raise ValueError("information_cutoff cannot be after generated_at")
        if self.generated_at > self.available_to_model_at:
            raise ValueError("available_to_model_at cannot precede generated_at")
        if (self.parent_claim_id is None) != (self.lineage_relation is None):
            raise ValueError("parent_claim_id and lineage_relation must be supplied together")
        if self.parent_claim_id is not None:
            _text("parent_claim_id", self.parent_claim_id)
            if self.parent_claim_id == self.claim_id:
                raise ValueError("parent_claim_id cannot reference itself")
        if self.lineage_relation is not None and (
            not isinstance(self.lineage_relation, LineageRelation)
            or self.lineage_relation not in _CLAIM_RELATIONS
        ):
            raise ValueError("lineage_relation must be an allowed claim relation")
        if (self.status is EvidenceStatus.DENIED) != (
            self.lineage_relation is LineageRelation.DENIAL
        ):
            raise ValueError("denied status and denial lineage must occur together")
        if self.lineage_relation is LineageRelation.CONFIRMATION and (
            self.status is not EvidenceStatus.CONFIRMED
        ):
            raise ValueError("confirmation lineage requires confirmed status")
        if self.lineage_relation is LineageRelation.SUPERSESSION and (
            self.status is not EvidenceStatus.SUPERSEDED
        ):
            raise ValueError("supersession lineage requires superseded status")

    @property
    def evidence_ids(self) -> tuple[str, ...]:
        """Canonical IDs in citation order, without duplicates."""
        return tuple(dict.fromkeys(span.evidence_id for span in self.spans))


_CLAIM_REQUIRED = frozenset((
    "claim_id", "claim_family_id", "claim_type", "statement", "status", "spans",
    "information_cutoff", "generated_at", "available_to_model_at",
    "extractor_version", "model_version", "prompt_version", "ontology_version",
    "data_snapshot_id",
))
_CLAIM_OPTIONAL = frozenset(("parent_claim_id", "lineage_relation"))


def _object_fields(
    value: Any, *, required: frozenset[str], optional: frozenset[str] = frozenset()
) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")
    missing = required - value.keys()
    extra = value.keys() - required - optional
    if missing or extra:
        raise ValueError(f"invalid object fields: missing={sorted(missing)}, extra={sorted(extra)}")
    return value


def _claim_from_dict(value: Any) -> StructuredClaim:
    fields = dict(_object_fields(value, required=_CLAIM_REQUIRED, optional=_CLAIM_OPTIONAL))
    if not isinstance(fields["spans"], list):
        raise ValueError("spans must be a JSON array")
    fields["spans"] = tuple(
        EvidenceSpan(**_object_fields(
            span, required=frozenset(("evidence_id", "start", "end", "quote"))
        ))
        for span in fields["spans"]
    )
    if not isinstance(fields["status"], str):
        raise ValueError("status must be a string")
    fields["status"] = EvidenceStatus(fields["status"])
    if fields.get("lineage_relation") is not None:
        if not isinstance(fields["lineage_relation"], str):
            raise ValueError("lineage_relation must be a string or null")
        fields["lineage_relation"] = LineageRelation(fields["lineage_relation"])
    for name in ("information_cutoff", "generated_at", "available_to_model_at"):
        if not isinstance(fields[name], str):
            raise ValueError(f"{name} must be an ISO-8601 string")
        fields[name] = datetime.fromisoformat(fields[name])
    return StructuredClaim(**fields)


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _invalid_constant(value: str) -> None:
    raise ValueError(f"non-JSON numeric constant: {value}")


class ClaimExtractionService:
    """Validate supplied extractions and atomically persist them without inference."""

    def __init__(self, repository: SQLiteResearchRepository) -> None:
        self._repository = repository

    def submit(self, records: tuple[StructuredClaim, ...]) -> tuple[AppendResult, ...]:
        if not isinstance(records, tuple) or not records or any(
            not isinstance(record, StructuredClaim) for record in records
        ):
            raise ValueError("records must be a non-empty tuple of StructuredClaim values")
        if len({record.claim_id for record in records}) != len(records):
            raise ValueError("claim IDs in one submission must be unique")
        return self._repository.append_claims(records)

    def submit_json(self, payload_json: str) -> tuple[AppendResult, ...]:
        """Accept schema version 1; parse the entire batch before any write.

        Each claim carries explicit provenance and times. A batch is an atomic
        transport unit, not an assertion of extraction completeness or accuracy.
        """
        _text("payload_json", payload_json)
        payload = _object_fields(
            json.loads(payload_json, object_pairs_hook=_unique_object,
                       parse_constant=_invalid_constant),
            required=frozenset(("schema_version", "claims")),
        )
        if payload["schema_version"] != "1":
            raise ValueError("schema_version must be '1'")
        if not isinstance(payload["claims"], list):
            raise ValueError("claims must be a JSON array")
        return self.submit(tuple(_claim_from_dict(value) for value in payload["claims"]))
