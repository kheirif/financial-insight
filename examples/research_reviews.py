"""Replay explicit synthetic reviews and adjudication without asserting truth.

Reviewer identities, decisions, and rationale are supplied fixtures. No reviewer
authentication, model call, causal validation, or performance evaluation runs.
"""

from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from causal_investment_engine import (
    ClaimExtractionService, EvidenceSpan, EvidenceStatus, IngestionEnvelope,
    IngestionService, LicenseClass, ResearchReview, ReviewDecision, ReviewRole,
    ReviewService, ReviewTargetType, SourceDefinition, SourceTier, SourceType,
    SourceUse, SQLiteResearchRepository, StructuredClaim,
)
from causal_investment_engine.repository.errors import PointInTimeIntegrityError


START = datetime(2026, 1, 1, 9, tzinfo=timezone.utc)
ONTOLOGY = "synthetic-review-ontology-v1"
SNAPSHOT = "synthetic-review-walkthrough-v1"


def at(hour: int, minute: int = 0) -> datetime:
    return START + timedelta(hours=hour, minutes=minute)


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def run_walkthrough() -> dict[str, object]:
    checks: list[str] = []
    with TemporaryDirectory(prefix="financial-insight-reviews-") as directory:
        database = Path(directory) / "research.sqlite3"
        with SQLiteResearchRepository(database) as repo:
            source = SourceDefinition(
                source_id="synthetic-review-reference", source_version_id="synthetic-review-reference-v1",
                source_name="Synthetic review fixtures", source_type=SourceType.COMPANY_IR,
                source_tier=SourceTier.PRIMARY, is_primary=True,
                license_class=LicenseClass.SYNTHETIC,
                allowed_uses=(SourceUse.RAW_STORAGE, SourceUse.INTERNAL_RESEARCH),
                license_reference="synthetic-review-policy-v1",
                redistribution_constraints="Synthetic fixture policy; redistribution is not authorized.",
                cadence="event_driven", enabled=True, provider="synthetic-fixtures",
                active_from=START, retrieved_at=START, available_to_model_at=START,
            )
            check(repo.append_source_definition(source).inserted, "Register the synthetic source")
            ingestion = IngestionService(repo)
            documents = (
                ("claim", 1, "Synthetic issuer reports a qualified packaging line with 100 units."),
                ("support", 2, "Synthetic supporting fixture repeats the announced 100-unit packaging line."),
                ("challenge", 2, "Synthetic challenge fixture states that customer qualification remains pending."),
                ("correction", 4, "Synthetic correction fixture confirms that qualification was not complete."),
                ("future", 5, "Synthetic later review basis was unavailable to the earlier reviewers."),
            )
            evidence_ids: dict[str, str] = {}
            for name, hour, content in documents:
                envelope = IngestionEnvelope(
                    evidence_id=f"synthetic-review-evidence:{name}",
                    document_family_id=f"synthetic-review-document:{name}",
                    source_id=source.source_id, source_version_id=source.source_version_id,
                    evidence_status=EvidenceStatus.REPORTED, title=f"Synthetic review {name}",
                    raw_content=content, first_published_at=at(hour, -2),
                    retrieved_at=at(hour, -1), available_to_model_at=at(hour),
                    adapter_name="synthetic-supplied-review", adapter_version="1",
                    requested_uses=(SourceUse.RAW_STORAGE, SourceUse.INTERNAL_RESEARCH),
                    provider_record_id=f"synthetic-review:{name}",
                )
                result = ingestion.ingest(envelope)
                check(result.inserted, "Persist review evidence before references are validated")
                evidence_ids[name] = result.record_id
            statement = documents[0][2]
            claim = StructuredClaim(
                claim_id="synthetic-reviewed-claim", claim_family_id="synthetic-reviewed-claim-family",
                claim_type="capacity_qualification", statement=statement, status=EvidenceStatus.REPORTED,
                spans=(EvidenceSpan(evidence_ids["claim"], 0, len(statement), statement),),
                information_cutoff=at(1), generated_at=at(1, 1), available_to_model_at=at(1, 5),
                extractor_version="manual-labels-v1", model_version="not_applicable_no_model",
                prompt_version="not_applicable_no_prompt", ontology_version=ONTOLOGY,
                data_snapshot_id=SNAPSHOT,
            )
            inserted_claims = ClaimExtractionService(repo).submit((claim,))
            check(inserted_claims[0].inserted, "Persist the exact review target")
            check(repo.list_reviews(target_type=ReviewTargetType.CLAIM, target_id=claim.claim_id,
                                    as_of=at(1, 5)) == (), "The target starts with no review decision")
            checks.append("Five synthetic basis documents and one exact persisted target preserve source provenance")

            alex = ResearchReview(
                review_id="review-alex-accept", target_type=ReviewTargetType.CLAIM, target_id=claim.claim_id,
                decision=ReviewDecision.ACCEPT, reviewer_id="synthetic-alex", role=ReviewRole.REVIEW,
                rationale="The supplied statement matches the announced capacity in this fixture.",
                evidence_ids=(evidence_ids["support"],),
                information_cutoff=at(2), generated_at=at(2, 1), available_to_model_at=at(2, 5),
                method_version="manual-synthetic-review-v1", model_version="not_applicable_no_model",
                prompt_version="not_applicable_no_prompt", ontology_version=ONTOLOGY,
                data_snapshot_id=SNAPSHOT,
            )
            blair = replace(
                alex, review_id="review-blair-reject", reviewer_id="synthetic-blair",
                decision=ReviewDecision.REJECT,
                rationale="The claim labels qualification complete despite the supplied pending-qualification evidence.",
                evidence_ids=(evidence_ids["challenge"],), generated_at=at(2, 2), available_to_model_at=at(2, 10),
            )
            adjudication = replace(
                alex, review_id="review-dana-adjudication", reviewer_id="synthetic-dana",
                role=ReviewRole.ADJUDICATION, decision=ReviewDecision.ABSTAIN,
                rationale="The supplied reviews disagree; record abstention until the qualification conflict is resolved.",
                evidence_ids=(evidence_ids["support"], evidence_ids["challenge"]),
                basis_review_ids=(alex.review_id, blair.review_id),
                information_cutoff=at(3), generated_at=at(3, 1), available_to_model_at=at(3, 5),
            )
            revised = replace(
                alex, review_id="review-alex-revised", decision=ReviewDecision.REJECT,
                rationale="The later supplied correction contradicts the original qualification label.",
                evidence_ids=(evidence_ids["correction"],),
                information_cutoff=at(4), generated_at=at(4, 1), available_to_model_at=at(4, 5),
                supersedes_review_id=alex.review_id,
            )
            reviews = (alex, blair, adjudication, revised)
            service = ReviewService(repo)
            results = service.submit(reviews)
            check(all(result.inserted for result in results), "Append the supplied reviews in one atomic batch")
            checks.append("Two explicit reviewer decisions and a third reviewer adjudication remain distinct")

            timeline = []
            for when, expected in (
                (at(1, 5), ()),
                (at(2, 5), (alex,)),
                (at(2, 10), (alex, blair)),
                (at(3, 5), (alex, blair, adjudication)),
                (at(4, 5), (blair, adjudication, revised)),
            ):
                active = repo.list_reviews(target_type=ReviewTargetType.CLAIM, target_id=claim.claim_id,
                                           as_of=when, active_only=True)
                check({item.review_id for item in active} == {item.review_id for item in expected},
                      "Only each reviewer/role's visible tail can be active")
                timeline.append({
                    "as_of": when.isoformat(), "state": "pending" if not active else "reviewed",
                    "active_reviews": [{"review_id": item.review_id, "reviewer_id": item.reviewer_id,
                                        "role": item.role.value, "decision": item.decision.value}
                                       for item in active],
                })
            check(repo.get_review(revised.review_id, as_of=revised.generated_at) is None,
                  "A generated revision cannot become visible before its availability")
            check(repo.get_review(alex.review_id, as_of=at(5)) == alex, "An earlier decision remains readable")
            check(repo.get_review(adjudication.review_id) == adjudication,
                  "Later reviewer revisions cannot change an adjudication's pinned basis")
            checks.append("Pending state, abstention, delayed revisions, and historical active tails replay point-in-time")
            check(repo.get_claim(claim.claim_id) == claim,
                  "Acceptance and rejection do not mutate or establish truth of the reviewed claim")
            checks.append("Review decisions preserve the original reported claim and its exact evidence")

            valid_prefix = replace(
                revised, review_id="rollback-review-valid", supersedes_review_id=revised.review_id,
                information_cutoff=at(4, 15), generated_at=at(4, 16), available_to_model_at=at(4, 17),
            )
            future_basis = replace(
                valid_prefix, review_id="rejected-review-future", supersedes_review_id=valid_prefix.review_id,
                evidence_ids=(evidence_ids["future"],), information_cutoff=at(4, 18),
                generated_at=at(4, 19), available_to_model_at=at(4, 20),
            )
            try:
                service.submit((valid_prefix, future_basis))
            except PointInTimeIntegrityError:
                pass
            else:
                raise AssertionError("Future basis evidence must reject the entire review batch")
            check(repo.list_reviews() == reviews, "A failed batch cannot retain its valid prefix")
            check({item.review_id for item in repo.list_reviews(active_only=True)} ==
                  {blair.review_id, adjudication.review_id, revised.review_id},
                  "A failed revision cannot replace an active decision")
            checks.append("Future review basis rejects atomically and preserves prior active decisions")

            retries = service.submit(reviews)
            check(all(not result.inserted for result in retries), "Exact review retries must be idempotent")
            persisted_reviews = repo.list_reviews()
            persisted_evidence = repo.list_evidence()
            checks.append("Exact retries preserve original review IDs, rationale, and provenance")

        with SQLiteResearchRepository(database) as reopened:
            check(reopened.list_reviews() == persisted_reviews, "Review history must survive database reopen")
            check(reopened.list_evidence() == persisted_evidence, "Basis evidence must survive database reopen")
            check(reopened.get_claim(claim.claim_id) == claim, "The review target must remain immutable")
            historical = reopened.list_reviews(as_of=at(3, 5), active_only=True)
            check({item.review_id for item in historical} == {alex.review_id, blair.review_id, adjudication.review_id},
                  "Reopen must preserve the historical acceptance before its later revision")
            check(all(not result.inserted for result in ReviewService(reopened).submit(reviews)),
                  "Retries after reopen must remain idempotent")
            checks.append("Reopen preserves evidence, target, review lineage, and historical active decisions")

    return {
        "fixture_only": True,
        "fixture_kind": "Hand-authored reviewer declarations; no authenticated identity, causal validation, or performance estimate.",
        "ontology_version": ONTOLOGY, "data_snapshot_id": SNAPSHOT, "ledger_as_of": at(5).isoformat(),
        "counts": {"sources": 1, "evidence": len(persisted_evidence), "claims": 1,
                   "reviews": len(persisted_reviews), "reviewers": len({item.reviewer_id for item in persisted_reviews})},
        "checks_passed": checks, "timeline": timeline,
        "target": {"claim_id": claim.claim_id, "status": claim.status.value},
        "rejected_batch": {"case": "future_review_basis", "error": "PointInTimeIntegrityError", "atomic": True},
        "reviews": [asdict(item) for item in persisted_reviews],
    }


if __name__ == "__main__":
    print(json.dumps(run_walkthrough(), indent=2, ensure_ascii=False, default=lambda value: value.isoformat()))
