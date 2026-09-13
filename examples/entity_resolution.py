"""Replay explicit synthetic entity declarations and mention decisions.

Names, aliases, and decisions are hand-authored fixtures. Exact-name candidate
discovery does not establish identity, and no model or external provider runs.
"""

from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from causal_investment_engine import (
    ClaimExtractionService, ClaimMention, EntityDefinition, EntityResolutionService,
    EntityType, EvidenceSpan, EvidenceStatus, IngestionEnvelope, IngestionService,
    LicenseClass, MentionStatus, SourceDefinition, SourceTier, SourceType, SourceUse,
    SQLiteResearchRepository, StructuredClaim,
)
from causal_investment_engine.repository.errors import PointInTimeIntegrityError


START = datetime(2026, 1, 1, 9, tzinfo=timezone.utc)
ONTOLOGY = "synthetic-entity-ontology-v1"
SNAPSHOT = "synthetic-entity-walkthrough-v1"


def at(hour: int, minute: int = 0) -> datetime:
    return START + timedelta(hours=hour, minutes=minute)


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def run_walkthrough() -> dict[str, object]:
    checks: list[str] = []
    with TemporaryDirectory(prefix="financial-insight-entities-") as directory:
        database = Path(directory) / "research.sqlite3"
        with SQLiteResearchRepository(database) as repo:
            source = SourceDefinition(
                source_id="synthetic-entity-reference", source_version_id="synthetic-entity-reference-v1",
                source_name="Synthetic entity fixtures", source_type=SourceType.COMPANY_IR,
                source_tier=SourceTier.PRIMARY, is_primary=True,
                license_class=LicenseClass.SYNTHETIC,
                allowed_uses=(SourceUse.RAW_STORAGE, SourceUse.INTERNAL_RESEARCH),
                license_reference="synthetic-entity-policy-v1",
                redistribution_constraints="Synthetic fixture policy; redistribution is not authorized.",
                cadence="event_driven", enabled=True, provider="synthetic-fixtures",
                active_from=START, retrieved_at=START, available_to_model_at=START,
            )
            check(repo.append_source_definition(source).inserted, "Register the synthetic source")
            ingestion = IngestionService(repo)
            documents = (
                ("release", 1, "🧪 Synthetic release: ACME reports a new packaging line."),
                ("alpha-directory", 2, "Synthetic Alpha Chip has the declared alias ACME."),
                ("beta-directory", 2, "Synthetic Acme Materials also has the declared alias ACME."),
                ("clarification", 3, "Synthetic clarification: ACME in this release denotes Synthetic Alpha Chip."),
                ("rename", 4, "Synthetic Alpha Chip is now named Alpha Packaging Systems; ACME remains an alias."),
                ("disable", 5, "Synthetic Acme Materials is disabled in this synthetic reference registry."),
            )
            evidence_ids: dict[str, str] = {}
            for name, hour, content in documents:
                envelope = IngestionEnvelope(
                    evidence_id=f"synthetic-entity-evidence:{name}",
                    document_family_id=f"synthetic-entity-document:{name}",
                    source_id=source.source_id, source_version_id=source.source_version_id,
                    evidence_status=EvidenceStatus.REPORTED, title=f"Synthetic entity {name}",
                    raw_content=content, first_published_at=at(hour, -2),
                    retrieved_at=at(hour, -1), available_to_model_at=at(hour),
                    adapter_name="synthetic-supplied-reference", adapter_version="1",
                    requested_uses=(SourceUse.RAW_STORAGE, SourceUse.INTERNAL_RESEARCH),
                    provider_record_id=f"synthetic-reference:{name}",
                )
                result = ingestion.ingest(envelope)
                check(result.inserted, "Persist each reference document before citing it")
                evidence_ids[name] = result.record_id

            release = documents[0][2]
            start = release.index("ACME")
            quote = release[start:]
            claim = StructuredClaim(
                claim_id="synthetic-entity-claim", claim_family_id="synthetic-entity-claim-family",
                claim_type="capacity", statement=quote, status=EvidenceStatus.REPORTED,
                spans=(EvidenceSpan(evidence_ids["release"], start, len(release), quote),),
                information_cutoff=at(1), generated_at=at(1, 1), available_to_model_at=at(1, 5),
                extractor_version="manual-labels-v1", model_version="not_applicable_no_model",
                prompt_version="not_applicable_no_prompt", ontology_version=ONTOLOGY,
                data_snapshot_id=SNAPSHOT,
            )
            inserted_claims = ClaimExtractionService(repo).submit((claim,))
            check(inserted_claims[0].inserted, "Persist the cited synthetic claim")
            checks.append("Six synthetic source documents and one claim preserve canonical evidence references")

            alpha = EntityDefinition(
                entity_id="synthetic-alpha", entity_version_id="synthetic-alpha-v1",
                entity_type=EntityType.ISSUER, canonical_name="Synthetic Alpha Chip",
                aliases=("ACME",), ontology_version=ONTOLOGY,
                evidence_ids=(evidence_ids["alpha-directory"],),
                observed_at=at(2), available_to_model_at=at(2, 5), enabled=True,
            )
            beta = EntityDefinition(
                entity_id="synthetic-beta", entity_version_id="synthetic-beta-v1",
                entity_type=EntityType.ISSUER, canonical_name="Synthetic Acme Materials",
                aliases=("ACME",), ontology_version=ONTOLOGY,
                evidence_ids=(evidence_ids["beta-directory"],),
                observed_at=at(2), available_to_model_at=at(2, 5), enabled=True,
            )
            renamed = replace(
                alpha, entity_version_id="synthetic-alpha-v2", canonical_name="Alpha Packaging Systems",
                aliases=("ACME", "Synthetic Alpha Chip"), evidence_ids=(evidence_ids["rename"],),
                observed_at=at(4), available_to_model_at=at(4, 5),
                supersedes_entity_version_id=alpha.entity_version_id,
            )
            disabled = replace(
                beta, entity_version_id="synthetic-beta-v2", enabled=False,
                evidence_ids=(evidence_ids["disable"],), observed_at=at(5),
                available_to_model_at=at(5, 5), supersedes_entity_version_id=beta.entity_version_id,
            )
            definitions = (alpha, beta, renamed, disabled)
            for definition in definitions:
                check(repo.append_entity_definition(definition).inserted, "Append each immutable entity version")
            service = EntityResolutionService(repo)
            candidate_timeline = []
            for when, expected in (
                (at(1, 5), ()),
                (at(2, 5), (alpha.entity_version_id, beta.entity_version_id)),
                (at(4, 5), (renamed.entity_version_id, beta.entity_version_id)),
                (at(5, 5), (renamed.entity_version_id,)),
            ):
                candidates = service.candidates("ACME", as_of=when, ontology_version=ONTOLOGY)
                ids = tuple(sorted(item.entity_version_id for item in candidates))
                check(ids == tuple(sorted(expected)), "Candidate lookup must use latest visible enabled versions")
                candidate_timeline.append({"as_of": when.isoformat(), "entity_version_ids": list(ids)})
            check(service.candidates("acme", as_of=at(5, 5), ontology_version=ONTOLOGY) == (),
                  "Candidate matching is exact and case-sensitive")
            check(repo.list_claim_mentions() == (), "Candidate discovery cannot create resolution records")
            checks.append("Shared aliases yield explicit candidates without creating or resolving a mention")

            span = EvidenceSpan(evidence_ids["release"], start, start + len("ACME"), "ACME")
            unresolved = ClaimMention(
                mention_id="mention-unresolved", claim_id=claim.claim_id, span=span,
                status=MentionStatus.UNRESOLVED, entity_version_ids=(),
                basis_evidence_ids=(evidence_ids["release"],),
                information_cutoff=at(1, 5), generated_at=at(1, 6), available_to_model_at=at(1, 10),
                method="manual-synthetic-label", method_version="1", ontology_version=ONTOLOGY,
                data_snapshot_id=SNAPSHOT,
            )
            ambiguous = replace(
                unresolved, mention_id="mention-ambiguous", status=MentionStatus.AMBIGUOUS,
                entity_version_ids=(alpha.entity_version_id, beta.entity_version_id),
                basis_evidence_ids=(evidence_ids["alpha-directory"], evidence_ids["beta-directory"]),
                information_cutoff=at(2, 5), generated_at=at(2, 6), available_to_model_at=at(2, 10),
                supersedes_mention_id=unresolved.mention_id,
            )
            resolved = replace(
                ambiguous, mention_id="mention-resolved", status=MentionStatus.RESOLVED,
                entity_version_ids=(alpha.entity_version_id,),
                basis_evidence_ids=(evidence_ids["clarification"],),
                information_cutoff=at(3), generated_at=at(3, 1), available_to_model_at=at(3, 10),
                supersedes_mention_id=ambiguous.mention_id,
            )
            mentions = (unresolved, ambiguous, resolved)
            results = service.submit(mentions)
            check(all(result.inserted for result in results), "Persist all explicit mention decisions atomically")
            mention_timeline = []
            for item in mentions:
                before = repo.get_claim_mention(item.mention_id, as_of=item.generated_at)
                active = repo.list_claim_mentions(
                    claim_id=claim.claim_id, as_of=item.available_to_model_at, active_only=True,
                )
                check(before is None, "A generated mention remains hidden before its availability")
                check(active == (item,), "Only the visible tail is active for this mention scope")
                mention_timeline.append({
                    "as_of": item.available_to_model_at.isoformat(), "mention_id": item.mention_id,
                    "status": item.status.value, "entity_version_ids": list(item.entity_version_ids),
                    "basis_evidence_ids": list(item.basis_evidence_ids),
                })
            checks.append("Unresolved, ambiguous, and resolved decisions remain separate historical records")

            check(repo.get_entity(alpha.entity_id, as_of=at(3)) == alpha, "A later rename cannot rewrite history")
            check(repo.get_entity(alpha.entity_id, as_of=at(5, 5)) == renamed, "Current reads expose the rename")
            check(repo.get_entity(beta.entity_id, as_of=at(5, 5)) == disabled, "Current reads retain disabled entities")
            check(repo.get_claim_mention(resolved.mention_id) == resolved,
                  "Entity revisions cannot retarget an already-pinned mention")
            check(repo.list_claim_mentions(active_only=True) == (resolved,), "The resolved fixture remains the current decision")
            checks.append("Later renames and disables preserve historical names and pinned resolution versions")

            valid_prefix = replace(
                resolved, mention_id="rollback-valid", supersedes_mention_id=resolved.mention_id,
                information_cutoff=at(3, 15), generated_at=at(3, 16), available_to_model_at=at(3, 17),
            )
            future_basis = replace(
                valid_prefix, mention_id="rejected-future-basis", supersedes_mention_id=valid_prefix.mention_id,
                basis_evidence_ids=(evidence_ids["disable"],), information_cutoff=at(3, 18),
                generated_at=at(3, 19), available_to_model_at=at(3, 20),
            )
            try:
                service.submit((valid_prefix, future_basis))
            except PointInTimeIntegrityError:
                pass
            else:
                raise AssertionError("Future basis evidence must reject the complete batch")
            check(repo.list_claim_mentions() == mentions, "A rejected batch cannot leave a valid prefix")
            check(repo.list_claim_mentions(active_only=True) == (resolved,), "Rollback must restore the original active tail")
            checks.append("Future resolution evidence rejects atomically without replacing the active decision")

            for definition in definitions:
                check(not repo.append_entity_definition(definition).inserted, "Entity retries must be idempotent")
            check(all(not result.inserted for result in service.submit(mentions)), "Mention retries must be idempotent")
            persisted_definitions = repo.list_entity_versions()
            persisted_entities = repo.list_entities()
            persisted_mentions = repo.list_claim_mentions()
            persisted_evidence = repo.list_evidence()
            checks.append("Exact retries preserve entity and mention audit history")

        with SQLiteResearchRepository(database) as reopened:
            check(reopened.list_entity_versions() == persisted_definitions, "Entity versions must survive reopen")
            check(reopened.list_entities() == persisted_entities, "Latest entity projection must survive reopen")
            check(reopened.list_claim_mentions() == persisted_mentions, "Mention history must survive reopen")
            check(reopened.list_evidence() == persisted_evidence, "Supporting evidence must survive reopen")
            check(reopened.get_claim(claim.claim_id) == claim, "The cited claim must survive reopen")
            check(reopened.list_claim_mentions(as_of=at(2, 10), active_only=True) == (ambiguous,),
                  "Reopen must preserve the earlier ambiguous decision")
            checks.append("Reopen preserves source evidence, claims, entity versions, and point-in-time decisions")

    return {
        "fixture_only": True,
        "fixture_kind": "Hand-authored synthetic identity declarations; no automated resolution or performance evaluation.",
        "ontology_version": ONTOLOGY, "data_snapshot_id": SNAPSHOT,
        "ledger_as_of": at(5, 5).isoformat(),
        "counts": {"sources": 1, "evidence": len(persisted_evidence), "claims": 1,
                   "entity_versions": len(persisted_definitions), "entities": len(persisted_entities),
                   "claim_mentions": len(persisted_mentions)},
        "checks_passed": checks, "candidate_timeline": candidate_timeline,
        "mention_timeline": mention_timeline,
        "rejected_batch": {"case": "future_basis_evidence", "error": "PointInTimeIntegrityError", "atomic": True},
        "entity_versions": [asdict(item) for item in persisted_definitions],
        "claim_mentions": [asdict(item) for item in persisted_mentions],
    }


if __name__ == "__main__":
    print(json.dumps(run_walkthrough(), indent=2, ensure_ascii=False, default=lambda value: value.isoformat()))
