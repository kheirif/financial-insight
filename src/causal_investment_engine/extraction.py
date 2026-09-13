"""Bounded English line/cue baseline with persisted, point-in-time provenance."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
import json
import re
from typing import TYPE_CHECKING

from .claims import (
    EvidenceSpan, StructuredClaim, _CLAIM_RELATIONS, _invalid_constant,
    _object_fields, _text, _unique_object,
)
from .contracts import EvidenceStatus, LineageRelation, _contract_datetime_utc

if TYPE_CHECKING:
    from .repository import SQLiteResearchRepository


@dataclass(frozen=True, slots=True)
class ExtractionAbstention:
    span: EvidenceSpan
    reason: str

    def __post_init__(self) -> None:
        if not isinstance(self.span, EvidenceSpan):
            raise ValueError("span must be an EvidenceSpan")
        _text("reason", self.reason)


@dataclass(frozen=True, slots=True)
class ExtractionRun:
    run_id: str
    evidence_id: str
    rules_evidence_id: str
    rules_content_hash: str
    claim_ids: tuple[str, ...]
    abstentions: tuple[ExtractionAbstention, ...]
    information_cutoff: datetime
    generated_at: datetime
    available_to_model_at: datetime
    extractor_version: str
    ontology_version: str
    data_snapshot_id: str

    def __post_init__(self) -> None:
        for name in ("run_id", "evidence_id", "rules_evidence_id", "extractor_version",
                     "ontology_version", "data_snapshot_id"):
            _text(name, getattr(self, name))
        if not isinstance(self.rules_content_hash, str) or not re.fullmatch(
            r"[0-9a-fA-F]{64}", self.rules_content_hash
        ):
            raise ValueError("rules_content_hash must be a SHA-256 hexadecimal string")
        object.__setattr__(self, "rules_content_hash", self.rules_content_hash.lower())
        if not isinstance(self.claim_ids, tuple):
            raise ValueError("claim_ids must be a tuple")
        for claim_id in self.claim_ids:
            _text("claim_ids", claim_id)
        if len(set(self.claim_ids)) != len(self.claim_ids):
            raise ValueError("claim_ids must be unique")
        if not isinstance(self.abstentions, tuple) or any(
            not isinstance(value, ExtractionAbstention) for value in self.abstentions
        ):
            raise ValueError("abstentions must be a tuple of ExtractionAbstention values")
        if len({value.span for value in self.abstentions}) != len(self.abstentions):
            raise ValueError("abstention spans must be unique")
        if any(value.span.evidence_id != self.evidence_id for value in self.abstentions):
            raise ValueError("abstentions must reference the run's source evidence")
        if not self.claim_ids and not self.abstentions:
            raise ValueError("an extraction run requires at least one claim or abstention")
        for name in ("information_cutoff", "generated_at", "available_to_model_at"):
            object.__setattr__(self, name, _contract_datetime_utc(name, getattr(self, name)))
        if not self.information_cutoff <= self.generated_at <= self.available_to_model_at:
            raise ValueError("run requires information_cutoff <= generated_at <= available_to_model_at")


@dataclass(frozen=True, slots=True)
class ExtractionLineage:
    """Caller-supplied lineage for the trimmed line beginning at exact offset start."""

    start: int
    claim_family_id: str
    parent_claim_id: str
    relation: LineageRelation

    def __post_init__(self) -> None:
        if type(self.start) is not int or self.start < 0:
            raise ValueError("start must be a nonnegative integer, not a bool or float")
        _text("claim_family_id", self.claim_family_id)
        _text("parent_claim_id", self.parent_claim_id)
        if not isinstance(self.relation, LineageRelation) or self.relation not in _CLAIM_RELATIONS:
            raise ValueError("relation must be an allowed claim LineageRelation")


def _phrases(value: object) -> tuple[str, ...]:
    if not isinstance(value, list) or not value:
        raise ValueError("cue lists must be nonempty JSON arrays")
    phrases = []
    for phrase in value:
        _text("cue", phrase)
        if (phrase != phrase.strip() or len(phrase.splitlines()) != 1
                or any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in phrase)):
            raise ValueError("cues must be trimmed single-line literal text")
        phrases.append(phrase.casefold())
    if len(set(phrases)) != len(phrases):
        raise ValueError("cues must be unique after casefolding")
    return tuple(phrases)


@dataclass(frozen=True, slots=True)
class _Rules:
    version: str
    ontology: str
    claim_types: tuple[tuple[str, tuple[str, ...]], ...]
    statuses: tuple[tuple[str, tuple[str, ...]], ...]
    negations: tuple[str, ...]


def _load_rules(content: str) -> _Rules:
    _text("rules content", content)
    value = _object_fields(
        json.loads(content, object_pairs_hook=_unique_object, parse_constant=_invalid_constant),
        required=frozenset(("schema_version", "rule_version", "ontology_version",
                            "claim_types", "status_cues", "negation_cues")),
    )
    if type(value["schema_version"]) is not int or value["schema_version"] != 1:
        raise ValueError("rules schema_version must be integer 1")
    _text("rule_version", value["rule_version"])
    _text("ontology_version", value["ontology_version"])
    types = value["claim_types"]
    if not isinstance(types, dict) or not types:
        raise ValueError("claim_types must be a nonempty object")
    for key in types:
        _text("claim_type", key)
    statuses = _object_fields(
        value["status_cues"], required=frozenset(("rumor", "reported", "confirmed", "denied"))
    )
    return _Rules(
        value["rule_version"], value["ontology_version"],
        tuple((key, _phrases(cues)) for key, cues in sorted(types.items())),
        tuple((key, _phrases(cues)) for key, cues in sorted(statuses.items())),
        _phrases(value["negation_cues"]),
    )


def _contains(text: str, phrases: tuple[str, ...]) -> bool:
    # Manifest text is escaped as literal text; it never supplies regex syntax.
    return any(re.search(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", text) for phrase in phrases)


def _line_spans(evidence_id: str, content: str) -> tuple[EvidenceSpan, ...]:
    spans = []
    offset = 0
    for line in content.splitlines(keepends=True):
        quote = line.strip()
        if quote:
            start = offset + len(line) - len(line.lstrip())
            spans.append(EvidenceSpan(evidence_id, start, start + len(quote), quote))
        offset += len(line)
    return tuple(spans)


class RuleBasedExtractor:
    """Read persisted literal cues, classify each nonblank source line, and audit it.

    A lexical status is an extraction proposal. It never establishes truth,
    corroboration, source independence, or causal validity. No model or network
    calls occur. Unsupported English constructions explicitly abstain.
    """

    def __init__(self, repository: SQLiteResearchRepository, rules_evidence_id: str) -> None:
        from .repository.errors import ReferentialIntegrityError

        _text("rules_evidence_id", rules_evidence_id)
        rules_record = repository.get_evidence(rules_evidence_id)
        if rules_record is None:
            raise ReferentialIntegrityError("rules must reference canonical persisted evidence")
        self._repository = repository
        self._rules_record = rules_record
        self._rules = _load_rules(rules_record.raw_content)

    def extract(
        self, evidence_id: str, *, information_cutoff: datetime,
        generated_at: datetime, available_to_model_at: datetime,
        data_snapshot_id: str, lineage: tuple[ExtractionLineage, ...] = (),
    ) -> ExtractionRun:
        from .repository.errors import PointInTimeIntegrityError, ReferentialIntegrityError

        _text("evidence_id", evidence_id)
        _text("data_snapshot_id", data_snapshot_id)
        cutoff = _contract_datetime_utc("information_cutoff", information_cutoff)
        generated = _contract_datetime_utc("generated_at", generated_at)
        available = _contract_datetime_utc("available_to_model_at", available_to_model_at)
        if not cutoff <= generated <= available:
            raise ValueError("extraction requires cutoff <= generated_at <= available_to_model_at")
        if not isinstance(lineage, tuple) or any(not isinstance(item, ExtractionLineage) for item in lineage):
            raise ValueError("lineage must be a tuple of ExtractionLineage values")
        lineages = {item.start: item for item in lineage}
        if len(lineages) != len(lineage):
            raise ValueError("lineage start offsets must be unique")
        source = self._repository.get_evidence(evidence_id)
        if source is None:
            raise ReferentialIntegrityError("source must reference canonical persisted evidence")
        rules_record = self._rules_record
        if source.available_to_model_at > cutoff or rules_record.available_to_model_at > cutoff:
            raise PointInTimeIntegrityError("source and rules must be model-visible by the cutoff")
        spans = _line_spans(evidence_id, source.raw_content)
        if set(lineages) - {span.start for span in spans}:
            raise ValueError("lineage start must identify an exact trimmed nonblank source line")
        context = {
            "source_id": evidence_id, "source_hash": source.content_hash,
            "rules_id": rules_record.evidence_id, "rules_hash": rules_record.content_hash,
            "cutoff": cutoff.isoformat(timespec="microseconds"),
            "generated": generated.isoformat(timespec="microseconds"),
            "available": available.isoformat(timespec="microseconds"),
            "snapshot": data_snapshot_id, "algorithm": "deterministic-rules-v1",
            "lineage": [
                {"start": item.start, "family": item.claim_family_id,
                 "parent": item.parent_claim_id, "relation": item.relation.value}
                for item in sorted(lineage, key=lambda item: item.start)
            ],
        }
        digest = sha256(json.dumps(context, sort_keys=True, separators=(",", ":"),
                                   ensure_ascii=False).encode("utf-8")).hexdigest()
        rules = self._rules
        extractor_version = f"deterministic-rules-v1:{rules.version}:{rules_record.content_hash}"
        claims: list[StructuredClaim] = []
        abstentions: list[ExtractionAbstention] = []
        for span in spans:
            text = span.quote.casefold()
            types = [name for name, cues in rules.claim_types if _contains(text, cues)]
            statuses = [name for name, cues in rules.statuses if _contains(text, cues)]
            parent = lineages.get(span.start)
            reason = None
            if source.language.casefold() != "en" and not source.language.casefold().startswith("en-"):
                reason = "unsupported_language"
            elif _contains(text, rules.negations):
                reason = "negated_language"
            elif not types:
                reason = "unsupported_claim_type"
            elif len(types) != 1:
                reason = "ambiguous_claim_type"
            elif not statuses:
                reason = "unsupported_status"
            elif len(statuses) != 1:
                reason = "ambiguous_status"
            elif statuses[0] == "denied" and parent is None:
                reason = "denial_requires_lineage"
            if reason is not None:
                if parent is not None:
                    raise ValueError("explicit lineage must identify an extractable line; " + reason)
                abstentions.append(ExtractionAbstention(span, reason))
                continue
            claim_id = f"claim:{digest}:{span.start}"
            claims.append(StructuredClaim(
                claim_id=claim_id,
                claim_family_id=(f"claim-family:{digest}:{span.start}" if parent is None
                                 else parent.claim_family_id),
                claim_type=types[0], statement=span.quote, status=EvidenceStatus(statuses[0]),
                spans=(span,), information_cutoff=cutoff, generated_at=generated,
                available_to_model_at=available, extractor_version=extractor_version,
                model_version="deterministic-rules-v1", prompt_version="not_applicable_no_prompt",
                ontology_version=rules.ontology, data_snapshot_id=data_snapshot_id,
                parent_claim_id=None if parent is None else parent.parent_claim_id,
                lineage_relation=None if parent is None else parent.relation,
            ))
        run = ExtractionRun(
            run_id=f"extraction:{digest}", evidence_id=evidence_id,
            rules_evidence_id=rules_record.evidence_id, rules_content_hash=rules_record.content_hash,
            claim_ids=tuple(claim.claim_id for claim in claims), abstentions=tuple(abstentions),
            information_cutoff=cutoff, generated_at=generated, available_to_model_at=available,
            extractor_version=extractor_version, ontology_version=rules.ontology,
            data_snapshot_id=data_snapshot_id,
        )
        self._repository.append_extraction_run(run, tuple(claims))
        return run
