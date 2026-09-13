"""Evaluate frozen synthetic line labels; this cannot satisfy a real-data gate."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from causal_investment_engine import EvidenceRecord, EvidenceStatus, SourceTier, SQLiteResearchRepository
from causal_investment_engine.extraction import RuleBasedExtractor
from causal_investment_engine.repository import PointInTimeIntegrityError


ROOT = Path(__file__).resolve().parents[1]
START = datetime(2026, 1, 1, 8, tzinfo=timezone.utc)


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def fixture_evidence(evidence_id: str, content: str, available: datetime) -> EvidenceRecord:
    return EvidenceRecord(
        evidence_id=evidence_id, document_family_id=f"fixture:{evidence_id}",
        source_name="Synthetic extraction fixture", source_tier=SourceTier.PRIMARY,
        evidence_status=EvidenceStatus.REPORTED, title=evidence_id, raw_content=content,
        content_hash=EvidenceRecord.sha256(content), first_published_at=available,
        retrieved_at=available, available_to_model_at=available,
        provider_record_id=evidence_id, metadata_json='{"synthetic":true}',
    )


def run_evaluation() -> dict[str, object]:
    rules_text = (ROOT / "config/extraction_rules.v1.json").read_text(encoding="utf-8")
    fixture_text = (ROOT / "tests/fixtures/extraction_holdout.v1.json").read_text(encoding="utf-8")
    fixture = json.loads(fixture_text)
    rules_hash = sha256(rules_text.encode("utf-8")).hexdigest()
    fixture_hash = sha256(fixture_text.encode("utf-8")).hexdigest()
    cutoff = START + timedelta(hours=2)
    generated = cutoff + timedelta(minutes=1)
    available = cutoff + timedelta(minutes=2)
    predicted = true_positive = gold = status_correct = status_total = exact_citations = 0
    abstained = 0
    results = []
    with TemporaryDirectory(prefix="financial-insight-extraction-") as directory:
        database = Path(directory) / "research.sqlite3"
        with SQLiteResearchRepository(database) as repo:
            repo.append_evidence(fixture_evidence("synthetic-rules-v1", rules_text, START))
            extractor = RuleBasedExtractor(repo, "synthetic-rules-v1")
            for case in fixture["cases"]:
                evidence_id = f"synthetic-holdout:{case['case_id']}"
                source = fixture_evidence(evidence_id, case["text"], START + timedelta(hours=1))
                repo.append_evidence(source)
                context = dict(information_cutoff=cutoff, generated_at=generated,
                               available_to_model_at=available, data_snapshot_id=fixture_hash)
                run = extractor.extract(evidence_id, **context)
                check(extractor.extract(evidence_id, **context) == run, "exact extraction retry changed")
                claims = tuple(repo.get_claim(claim_id) for claim_id in run.claim_ids)
                predicted += len(claims)
                gold += case["claim_type"] is not None
                abstained += bool(run.abstentions)
                for claim in claims:
                    check(claim is not None, "extraction claim missing")
                    span = claim.spans[0]
                    exact = span.quote == source.raw_content[span.start:span.end]
                    exact_citations += exact
                    correct_type = claim.claim_type == case["claim_type"]
                    expected_quote = case["text"].strip()
                    if correct_type and span.quote == expected_quote:
                        true_positive += 1
                        status_total += 1
                        status_correct += claim.status.value == case["status"]
                results.append({
                    "case_id": case["case_id"],
                    "predictions": [{"claim_type": claim.claim_type, "status": claim.status.value}
                                    for claim in claims],
                    "abstention_reasons": [item.reason for item in run.abstentions],
                })
            check(not repo.list_extraction_runs(as_of=generated), "runs leaked before availability")
            check(not repo.list_claims(as_of=generated), "claims leaked before availability")
            check(len(repo.list_extraction_runs(as_of=available)) == len(results), "missing run history")
            before = len(repo.list_extraction_runs())
            try:
                extractor.extract(
                    "synthetic-holdout:capacity-report", information_cutoff=START - timedelta(seconds=1),
                    generated_at=generated, available_to_model_at=available, data_snapshot_id=fixture_hash,
                )
            except PointInTimeIntegrityError:
                pass
            else:
                raise AssertionError("future rules/source were accepted")
            check(len(repo.list_extraction_runs()) == before, "rejected extraction persisted a run")
        with SQLiteResearchRepository(database) as repo:
            check(len(repo.list_extraction_runs()) == len(results), "reopened runs changed")
            check(len(repo.list_claims()) == predicted, "reopened claims changed")
    return {
        "evaluation_kind": "frozen_synthetic_software_validation",
        "fixture_id": fixture["fixture_id"], "fixture_content_hash": fixture_hash,
        "rules_content_hash": rules_hash,
        "counts": {"source_lines": len(results), "gold_claims": gold,
                   "emitted_claims": predicted, "true_positive_types_and_spans": true_positive,
                   "abstained_lines": abstained},
        "metrics": {
            "type_span_precision": true_positive / predicted if predicted else None,
            "type_span_recall": true_positive / gold if gold else None,
            "status_accuracy_on_matched_claims": status_correct / status_total if status_total else None,
            "exact_citation_rate": exact_citations / predicted if predicted else None,
            "line_coverage": predicted / len(results),
            "line_abstention_rate": abstained / len(results),
        },
        "checks": ["exact_retries", "delayed_availability", "future_input_rejection", "reopen_roundtrip"],
        "real_data_release_gate_met": False,
        "limitations": ["hand_authored_synthetic_labels", "no_independent_annotators",
                        "literal_english_line_cues", "denials_require_explicit_lineage",
                        "unseen_wording_abstains", "no_semantic_or_causal_validation"],
        "cases": results,
    }


if __name__ == "__main__":
    print(json.dumps(run_evaluation(), sort_keys=True, indent=2, allow_nan=False))
