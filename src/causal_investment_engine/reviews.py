"""Immutable review declarations; accepting a hypothesis does not validate causality."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import TYPE_CHECKING

from .claims import _text
from .contracts import _contract_datetime_utc
from .entities import _strings

if TYPE_CHECKING:
    from .repository import AppendResult, SQLiteResearchRepository


class ReviewTargetType(str, Enum):
    CLAIM = "claim"
    MENTION = "mention"
    CAUSAL_EDGE = "causal_edge"


class ReviewDecision(str, Enum):
    ACCEPT = "accept"
    REJECT = "reject"
    ABSTAIN = "abstain"


class ReviewRole(str, Enum):
    REVIEW = "review"
    ADJUDICATION = "adjudication"


@dataclass(frozen=True, slots=True)
class ResearchReview:
    """A supplied, evidence-backed decision about one immutable research target.

    Reviewer identity and method are declarations. A review neither mutates its
    target nor promotes claim status. Adjudication references existing reviews;
    the repository enforces distinct reviewer identities, not their independence.
    """

    review_id: str
    target_type: ReviewTargetType
    target_id: str
    decision: ReviewDecision
    reviewer_id: str
    role: ReviewRole
    rationale: str
    evidence_ids: tuple[str, ...]
    information_cutoff: datetime
    generated_at: datetime
    available_to_model_at: datetime
    method_version: str
    model_version: str
    prompt_version: str
    ontology_version: str
    data_snapshot_id: str
    basis_review_ids: tuple[str, ...] = ()
    supersedes_review_id: str | None = None

    def __post_init__(self) -> None:
        for name in ("review_id", "target_id", "reviewer_id", "rationale",
                     "method_version", "model_version", "prompt_version",
                     "ontology_version", "data_snapshot_id"):
            _text(name, getattr(self, name))
        for name, kind in (("target_type", ReviewTargetType), ("decision", ReviewDecision),
                           ("role", ReviewRole)):
            if not isinstance(getattr(self, name), kind):
                raise ValueError(f"{name} must be a {kind.__name__}")
        object.__setattr__(self, "evidence_ids", _strings("evidence_ids", self.evidence_ids))
        object.__setattr__(self, "basis_review_ids", _strings(
            "basis_review_ids", self.basis_review_ids, allow_empty=True
        ))
        if self.review_id in self.basis_review_ids:
            raise ValueError("review cannot cite itself as its basis")
        if self.role is ReviewRole.REVIEW and self.basis_review_ids:
            raise ValueError("ordinary reviews cannot supply adjudication basis reviews")
        if self.role is ReviewRole.ADJUDICATION and len(self.basis_review_ids) < 2:
            raise ValueError("adjudication requires at least two basis reviews")
        for name in ("information_cutoff", "generated_at", "available_to_model_at"):
            object.__setattr__(self, name, _contract_datetime_utc(name, getattr(self, name)))
        if not self.information_cutoff <= self.generated_at <= self.available_to_model_at:
            raise ValueError("review requires information_cutoff <= generated_at <= available_to_model_at")
        if self.supersedes_review_id is not None:
            _text("supersedes_review_id", self.supersedes_review_id)
            if self.supersedes_review_id == self.review_id:
                raise ValueError("review cannot supersede itself")


class ReviewService:
    """Persist supplied decisions atomically; no reviewer or consensus is inferred."""

    def __init__(self, repository: SQLiteResearchRepository) -> None:
        self._repository = repository

    def submit(self, records: tuple[ResearchReview, ...]) -> tuple[AppendResult, ...]:
        if not isinstance(records, tuple) or not records or any(
            not isinstance(record, ResearchReview) for record in records
        ):
            raise ValueError("records must be a non-empty tuple of ResearchReview values")
        if len({record.review_id for record in records}) != len(records):
            raise ValueError("review IDs in a submission must be unique")
        return self._repository.append_reviews(records)
