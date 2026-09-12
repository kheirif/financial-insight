"""Replay supplied synthetic claim labels through the deterministic boundary.

No model runs and no claim is inferred from source text. The labels below are
hand-authored acceptance fixtures, not an extraction benchmark or a performance
estimate. Run after installing the package; checked ledger results print as JSON.
"""

from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from causal_investment_engine import (
    ClaimExtractionService, CompanyIRAdapter, IngestionService, LicenseClass,
    SourceDefinition, SourceTier, SourceType, SourceUse, SQLiteResearchRepository,
)
from causal_investment_engine.repository.errors import (
    ImmutableRecordConflict, PointInTimeIntegrityError, ReferentialIntegrityError,
)


START = datetime(2026, 1, 1, 9, tzinfo=timezone.utc)
SNAPSHOT = "synthetic-claim-walkthrough-v1"
FAMILY = "synthetic-chipco:packaging-qualification"
PREFIX = "🧪 Synthetic release — "
LABELS = (
    ("report", "reported", None,
     "Synthetic issuer reports customer qualification of a 100-unit packaging line."),
    ("denial", "denied", "denial",
     "Synthetic issuer denies that customer qualification is complete."),
    ("correction", "reported", "correction",
     "Synthetic issuer corrects capacity to 90 units; qualification is pending."),
    ("confirmation", "confirmed", "confirmation",
     "Synthetic issuer confirms customer qualification of the 90-unit line."),
)


def check(condition: bool, message: str) -> None:
    """Keep checks active under optimized Python, including their evaluated reads."""
    if not condition:
        raise AssertionError(message)


def at(hour: int, minute: int = 0) -> datetime:
    return START + timedelta(hours=hour, minutes=minute)


def payload(claims: list[dict[str, object]]) -> str:
    return json.dumps({"schema_version": "1", "claims": claims}, ensure_ascii=False)


def run_walkthrough() -> dict[str, object]:
    checks: list[str] = []
    rejection_results: list[dict[str, object]] = []
    with TemporaryDirectory(prefix="financial-insight-claims-") as directory:
        database = Path(directory) / "research.sqlite3"
        with SQLiteResearchRepository(database) as repo:
            source = SourceDefinition(
                source_id="synthetic-claim-ir", source_version_id="synthetic-claim-ir-v1",
                source_name="Synthetic claim fixture issuer", source_type=SourceType.COMPANY_IR,
                source_tier=SourceTier.PRIMARY, is_primary=True,
                license_class=LicenseClass.SYNTHETIC,
                allowed_uses=(SourceUse.RAW_STORAGE, SourceUse.INTERNAL_RESEARCH),
                license_reference="synthetic-claim-policy-v1",
                redistribution_constraints="Synthetic fixture policy; no redistribution permission.",
                cadence="event_driven", enabled=True, canonical_domain="ir.example.test",
                active_from=START, retrieved_at=START, available_to_model_at=START,
            )
            registration = repo.append_source_definition(source)
            check(registration.inserted, "The fixture source must be registered")
            ingestion = IngestionService(repo)
            adapter = CompanyIRAdapter()
            envelopes = []
            supplied: list[dict[str, object]] = []
            for index, (name, status, relation, quote) in enumerate(LABELS, start=1):
                metadata: dict[str, object] = {
                    "source_id": source.source_id,
                    "source_version_id": source.source_version_id,
                    "issuer_id": "synthetic-chipco", "release_id": name,
                    "canonical_url": f"https://ir.example.test/claim-fixtures/{name}",
                    "title": f"Synthetic packaging qualification {name}",
                    "evidence_status": status,
                    "first_published_at": at(index, -2),
                    "retrieved_at": at(index, -1),
                    "available_to_model_at": at(index),
                    "requested_uses": ["raw_storage", "internal_research"],
                    "metadata_json": '{"fixture":true,"labels":"hand-authored"}',
                }
                if envelopes:
                    metadata.update(
                        root_release_id="report",
                        parent_evidence_id=envelopes[-1].evidence_id,
                        lineage_relation=relation,
                    )
                envelope = adapter.to_envelope(PREFIX + quote + "\n", metadata=metadata)
                ingestion_result = ingestion.ingest(envelope)
                check(ingestion_result.inserted, "Each release version must be persisted")
                check(
                    ingestion_result.record_id == envelope.evidence_id,
                    "Claims must cite canonical evidence identifiers",
                )
                claim: dict[str, object] = {
                    "claim_id": f"claim-{name}", "claim_family_id": FAMILY,
                    "claim_type": "capacity_qualification", "statement": quote,
                    "status": status,
                    "spans": [{
                        "evidence_id": ingestion_result.record_id,
                        "start": len(PREFIX), "end": len(PREFIX) + len(quote), "quote": quote,
                    }],
                    "information_cutoff": at(index).isoformat(),
                    "generated_at": at(index, 2).isoformat(),
                    "available_to_model_at": at(index, 5).isoformat(),
                    "extractor_version": "manual-synthetic-labels-v1",
                    "model_version": "not_applicable_no_model",
                    "prompt_version": "not_applicable_no_prompt",
                    "ontology_version": "synthetic-claim-ontology-v1",
                    "data_snapshot_id": SNAPSHOT,
                }
                if supplied:
                    claim.update(
                        parent_claim_id=supplied[-1]["claim_id"], lineage_relation=relation,
                    )
                supplied.append(claim)
                envelopes.append(envelope)
            checks.append("Four synthetic source versions preserve ingestion policy and evidence lineage")

            service = ClaimExtractionService(repo)
            results = service.submit_json(payload(supplied))
            check(len(results) == 4 and all(result.inserted for result in results),
                  "The supplied claim batch must insert all four records")
            persisted = repo.list_claims(claim_family_id=FAMILY)
            check(tuple(claim.claim_id for claim in persisted) == tuple(
                claim["claim_id"] for claim in supplied
            ), "Claim history must preserve the fixture's availability order")
            checks.append("Strict supplied JSON creates four immutable claim records in one batch")

            for record, (_, expected_status, expected_relation, _) in zip(persisted, LABELS):
                check(record.status.value == expected_status, "Explicit status must survive storage")
                relation = None if record.lineage_relation is None else record.lineage_relation.value
                check(relation == expected_relation, "Explicit lineage must survive storage")
                for span in record.spans:
                    evidence = repo.get_evidence(span.evidence_id, as_of=record.information_cutoff)
                    check(evidence is not None, "Every cited source must be visible by the cutoff")
                    check(evidence.raw_content[span.start:span.end] == span.quote,
                          "Unicode codepoint offsets must reproduce the exact evidence quote")
                    check(span.start == len(PREFIX), "The emoji prefix uses codepoints, not UTF-8 bytes")
            checks.append("Exact Unicode evidence spans and explicit claim labels survive round trips")

            timeline = []
            for index, record in enumerate(persisted, start=1):
                before = repo.list_claims(claim_family_id=FAMILY, as_of=at(index))
                visible = repo.list_claims(claim_family_id=FAMILY, as_of=at(index, 5))
                check(len(before) == index - 1, "Generation must not make a claim visible early")
                check(len(visible) == index, "Availability must include the new claim exactly at the cutoff")
                check(repo.get_claim(record.claim_id, as_of=at(index, 4)) is None,
                      "A generated claim must remain hidden until model availability")
                check(repo.get_claim(record.claim_id, as_of=at(index, 5)) == record,
                      "The claim must be visible at its exact availability boundary")
                timeline.append({
                    "evidence_available_at": at(index).isoformat(),
                    "claim_available_at": at(index, 5).isoformat(),
                    "visible_claim_ids_before": [item.claim_id for item in before],
                    "visible_claim_ids": [item.claim_id for item in visible],
                    "latest_status": visible[-1].status.value,
                    "latest_relation": None if record.lineage_relation is None else record.lineage_relation.value,
                })
            checks.append("Claim availability controls replay independently of publication and generation")

            retries = service.submit_json(payload(supplied))
            check(all(not result.inserted for result in retries), "An exact JSON retry must be idempotent")
            check(repo.list_claims() == persisted, "A retry must preserve every audit record")
            checks.append("Exact batch retries preserve the original immutable records")

            # Each batch starts with a valid new root; rejecting its second item
            # must leave neither item behind. No failed input is persisted.
            for case, expected_error in (
                ("future_evidence", PointInTimeIntegrityError),
                ("mismatched_span", ReferentialIntegrityError),
            ):
                valid = deepcopy(supplied[0])
                valid.update(claim_id=f"rollback-valid-{case}", claim_family_id=f"rollback-family-{case}")
                invalid = deepcopy(supplied[0])
                invalid.update(claim_id=f"rejected-{case}", claim_family_id=f"rejected-family-{case}")
                if case == "future_evidence":
                    invalid["spans"] = deepcopy(supplied[-1]["spans"])
                else:
                    # Preserve quote length and structurally valid offsets so
                    # canonical persisted content, not local shape, rejects it.
                    invalid["spans"][0]["quote"] = "X" + invalid["spans"][0]["quote"][1:]
                try:
                    service.submit_json(payload([valid, invalid]))
                except expected_error:
                    pass
                else:
                    raise AssertionError(f"The {case} batch must be rejected")
                check(repo.list_claims() == persisted, f"The {case} batch must roll back completely")
                check(repo.get_claim(valid["claim_id"]) is None, "A valid prefix cannot survive a rejected batch")
                rejection_results.append({"case": case, "error": expected_error.__name__, "atomic": True})
            checks.append("Future-evidence and mismatched-span batches reject atomically")

            conflicting = deepcopy(supplied[0])
            conflicting["extractor_version"] = "different-manual-label-procedure"
            try:
                service.submit_json(payload([conflicting]))
            except ImmutableRecordConflict:
                pass
            else:
                raise AssertionError("Changing extraction provenance under an existing ID must fail")
            check(repo.list_claims() == persisted, "A conflicting retry must preserve claim history")
            checks.append("Changed extraction provenance under an existing claim ID fails loudly")
            persisted_evidence = repo.list_evidence()

        with SQLiteResearchRepository(database) as reopened:
            check(reopened.list_claims() == persisted, "Claim records must survive database reopen")
            check(reopened.list_evidence() == persisted_evidence, "Source evidence must survive database reopen")
            reopened_retries = ClaimExtractionService(reopened).submit(tuple(persisted))
            check(all(not result.inserted for result in reopened_retries),
                  "Typed retries after reopen must be idempotent")
            check(reopened.list_claims(as_of=at(1)) == (), "Reopen must preserve historical claim invisibility")
            checks.append("Reopen preserves claims, evidence, historical visibility, and typed retries")

    return {
        "fixture_only": True,
        "fixture_kind": "Hand-authored synthetic labels; no model inference or performance evaluation.",
        "data_snapshot_id": SNAPSHOT,
        "ledger_as_of": at(4, 5).isoformat(),
        "counts": {"sources": 1, "evidence": len(persisted_evidence), "claims": len(persisted), "claim_families": 1},
        "checks_passed": checks,
        "timeline": timeline,
        "rejected_batches": rejection_results,
        "claims": [asdict(record) | {"evidence_ids": list(record.evidence_ids)} for record in persisted],
    }


if __name__ == "__main__":
    print(json.dumps(run_walkthrough(), indent=2, ensure_ascii=False, default=lambda value: value.isoformat()))
