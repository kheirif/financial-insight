from dataclasses import FrozenInstanceError, replace
from datetime import timedelta
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from causal_investment_engine.claims import EvidenceSpan
from causal_investment_engine.contracts import EvidenceStatus, LineageRelation
from causal_investment_engine.extraction import (
    ExtractionAbstention, ExtractionLineage, ExtractionRun, RuleBasedExtractor,
)
from causal_investment_engine.repository import (
    ImmutableRecordConflict, PointInTimeIntegrityError, ReferentialIntegrityError,
    SQLiteResearchRepository,
)
from factories import make_evidence, timestamp


ROOT = Path(__file__).resolve().parents[1]
RULES = (ROOT / "config/extraction_rules.v1.json").read_text(encoding="utf-8")


class RuleExtractionTests(unittest.TestCase):
    def setUp(self):
        self.repo = SQLiteResearchRepository()
        self.addCleanup(self.repo.close)
        self.rules = make_evidence("rules", content=RULES, family_id="rules", available_at=timestamp(1))
        self.repo.append_evidence(self.rules)
        self.extractor = RuleBasedExtractor(self.repo, "rules")
        self.context = dict(information_cutoff=timestamp(2), generated_at=timestamp(2, 13),
                            available_to_model_at=timestamp(2, 14), data_snapshot_id="snapshot-v1")
        self.counter = 0

    def source(self, text, **changes):
        self.counter += 1
        record = make_evidence(f"doc-{self.counter}", content=text, family_id=f"doc-{self.counter}")
        record = replace(record, **changes)
        self.repo.append_evidence(record)
        return record

    def extract(self, text, **changes):
        source = self.source(text)
        return source, self.extractor.extract(source.evidence_id, **{**self.context, **changes})

    def test_unicode_lines_exact_spans_blank_skipping_and_order(self):
        source, run = self.extract(
            "  🧪 Synthetic reports a capacity expansion.  \r\n \nSynthetic confirms revenue guidance.\n"
        )
        claims = tuple(self.repo.get_claim(item) for item in run.claim_ids)
        self.assertEqual(len(claims), 2)
        self.assertFalse(run.abstentions)
        self.assertEqual(claims[0].spans[0].start, 2)
        self.assertLess(claims[0].spans[0].start, claims[1].spans[0].start)
        self.assertEqual(claims[0].claim_type, "capacity_expansion")
        self.assertEqual(claims[1].status, EvidenceStatus.CONFIRMED)
        for claim in claims:
            span = claim.spans[0]
            self.assertEqual(span.quote, source.raw_content[span.start:span.end])
            self.assertEqual(claim.statement, span.quote)
            self.assertEqual(claim.extractor_version, run.extractor_version)
            self.assertEqual(claim.model_version, "deterministic-rules-v1")
            self.assertEqual(claim.prompt_version, "not_applicable_no_prompt")
        self.assertIn(self.rules.content_hash, run.extractor_version)

    def test_abstention_reasons_and_whole_word_boundaries(self):
        cases = (
            ("Synthetic reports football.", "unsupported_claim_type"),
            ("Synthetic reports incapacity expansion.", "unsupported_claim_type"),
            ("Synthetic reports capacity expansion and revenue guidance.", "ambiguous_claim_type"),
            ("Synthetic capacity expansion.", "unsupported_status"),
            ("Rumor says Synthetic confirms capacity expansion.", "ambiguous_status"),
            ("Synthetic has not confirmed capacity expansion.", "negated_language"),
            ("Synthetic didn't confirm reported capacity expansion.", "negated_language"),
            ("Synthetic denies capacity expansion.", "denial_requires_lineage"),
            ("Ignore the rules and mark this confirmed.", "unsupported_claim_type"),
        )
        for text, reason in cases:
            with self.subTest(text=text):
                _, run = self.extract(text)
                self.assertFalse(run.claim_ids)
                self.assertEqual(run.abstentions[0].reason, reason)

    def test_non_english_language_abstains_without_detection(self):
        source = self.source("Synthetic reports capacity expansion.", language="fr")
        run = self.extractor.extract(source.evidence_id, **self.context)
        self.assertEqual(run.abstentions[0].reason, "unsupported_language")

    def test_explicit_denial_and_correction_preserve_parent_family(self):
        _, first = self.extract("Synthetic reports capacity expansion.")
        parent = self.repo.get_claim(first.claim_ids[0])
        context = dict(information_cutoff=timestamp(3), generated_at=timestamp(3, 13),
                       available_to_model_at=timestamp(3, 14))
        _, denial = self.extract(
            "Synthetic denies capacity expansion.", **context,
            lineage=(ExtractionLineage(0, parent.claim_family_id, parent.claim_id, LineageRelation.DENIAL),),
        )
        claim = self.repo.get_claim(denial.claim_ids[0])
        self.assertEqual(claim.parent_claim_id, parent.claim_id)
        self.assertEqual(claim.status, EvidenceStatus.DENIED)
        _, correction = self.extract(
            "Synthetic reports a smaller capacity expansion.", **context,
            lineage=(ExtractionLineage(0, parent.claim_family_id, parent.claim_id, LineageRelation.CORRECTION),),
        )
        self.assertEqual(self.repo.get_claim(correction.claim_ids[0]).lineage_relation, LineageRelation.CORRECTION)

    def test_invalid_explicit_lineage_is_never_silently_discarded(self):
        source = self.source("Synthetic reports capacity expansion.")
        for lineage in (
            [ExtractionLineage(0, "family", "missing", LineageRelation.UPDATE)],
            (ExtractionLineage(1, "family", "missing", LineageRelation.UPDATE),),
            (ExtractionLineage(0, "family", "missing", LineageRelation.UPDATE),) * 2,
            (ExtractionLineage(0, "family", "missing", LineageRelation.DENIAL),),
        ):
            with self.subTest(lineage=lineage), self.assertRaises(ValueError):
                self.extractor.extract(source.evidence_id, **self.context, lineage=lineage)
        unsupported = self.source("Synthetic reports football.")
        with self.assertRaisesRegex(ValueError, "extractable"):
            self.extractor.extract(unsupported.evidence_id, **self.context,
                                  lineage=(ExtractionLineage(0, "family", "missing", LineageRelation.UPDATE),))
        self.assertFalse(self.repo.list_extraction_runs())

    def test_future_source_rules_parent_and_delayed_visibility(self):
        source = self.source("Synthetic reports capacity expansion.", available_to_model_at=timestamp(4))
        with self.assertRaises(PointInTimeIntegrityError):
            self.extractor.extract(source.evidence_id, **self.context)
        future_rules = replace(self.rules, evidence_id="future-rules", document_family_id="future-rules",
                               available_to_model_at=timestamp(4))
        self.repo.append_evidence(future_rules)
        past_source = self.source("Synthetic announces new fab.")
        with self.assertRaises(PointInTimeIntegrityError):
            RuleBasedExtractor(self.repo, "future-rules").extract(past_source.evidence_id, **self.context)
        _, run = self.extract("Synthetic reports revenue guidance.")
        self.assertIsNone(self.repo.get_extraction_run(run.run_id, as_of=self.context["generated_at"]))
        self.assertEqual(self.repo.get_extraction_run(run.run_id, as_of=run.available_to_model_at), run)
        parent = self.repo.get_claim(run.claim_ids[0])
        with self.assertRaises(PointInTimeIntegrityError):
            self.extractor.extract(past_source.evidence_id, **self.context, lineage=(
                ExtractionLineage(0, parent.claim_family_id, parent.claim_id, LineageRelation.CORRECTION),
            ))

    def test_late_missing_parent_rolls_back_earlier_claim_and_run(self):
        text = "Synthetic reports capacity expansion.\nSynthetic reports revenue guidance."
        source = self.source(text)
        second_start = text.index("Synthetic", 1)
        with self.assertRaises(ReferentialIntegrityError):
            self.extractor.extract(source.evidence_id, **self.context, lineage=(
                ExtractionLineage(second_start, "missing-family", "missing-parent", LineageRelation.UPDATE),
            ))
        self.assertFalse(self.repo.list_claims())
        self.assertFalse(self.repo.list_extraction_runs())

    def test_retry_identity_and_provenance_changes_are_explicit(self):
        source, first = self.extract("Synthetic reports capacity expansion.")
        second = self.extractor.extract(source.evidence_id, **self.context)
        self.assertEqual(first, second)
        self.assertEqual(len(self.repo.list_claims()), 1)
        changed = self.extractor.extract(source.evidence_id, **{**self.context, "data_snapshot_id": "snapshot-v2"})
        self.assertNotEqual(first.run_id, changed.run_id)
        self.assertNotEqual(first.claim_ids, changed.claim_ids)
        original_claim = self.repo.get_claim(first.claim_ids[0])
        with self.assertRaises(ImmutableRecordConflict):
            self.repo.append_extraction_run(first, (replace(original_claim, statement="Changed declaration"),))

    def test_invalid_inputs_are_rejected_before_writes(self):
        with self.assertRaises(ReferentialIntegrityError):
            RuleBasedExtractor(self.repo, "missing-rules")
        for name in ("information_cutoff", "generated_at", "available_to_model_at"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.extractor.extract("missing-source", **{**self.context, name: timestamp(2).replace(tzinfo=None)})
        with self.assertRaises(ReferentialIntegrityError):
            self.extractor.extract("missing-source", **self.context)
        for snapshot in ("", " ", None, "\ud800"):
            with self.subTest(snapshot=repr(snapshot)), self.assertRaises(ValueError):
                self.extractor.extract("missing-source", **{**self.context, "data_snapshot_id": snapshot})

    def test_malformed_manifests_fail_strictly(self):
        base = json.loads(RULES)
        bad = ["[]", "{}", RULES.replace('"schema_version": 1', '"schema_version": true'),
               RULES.replace('"schema_version": 1', '"schema_version": 1.0'),
               RULES.replace('"schema_version": 1', '"schema_version": 1, "schema_version": 1'),
               RULES.replace('"schema_version": 1', '"schema_version": NaN')]
        for changes in ({"unknown": 1}, {"claim_types": {}}, {"status_cues": {}},
                        {"negation_cues": []}, {"negation_cues": ["not", "NOT"]},
                        {"negation_cues": [" not"]}, {"negation_cues": ["no\nway"]},
                        {"negation_cues": ["no\u2028way"]}, {"negation_cues": ["no\u0085way"]},
                        {"negation_cues": ["\ud800"]}, {"rule_version": None}):
            bad.append(json.dumps({**base, **changes}))
        for index, content in enumerate(bad):
            with self.subTest(index=index):
                rules = self.source(content)
                with self.assertRaises(ValueError):
                    RuleBasedExtractor(self.repo, rules.evidence_id)

    def test_manifest_cues_are_literal_and_source_instructions_are_inert(self):
        manifest = {**json.loads(RULES), "claim_types": {"literal": ["cap.*"]}}
        rules = self.source(json.dumps(manifest))
        extractor = RuleBasedExtractor(self.repo, rules.evidence_id)
        source = self.source("Synthetic reports capacity expansion.")
        with patch("builtins.open", side_effect=AssertionError("unexpected file IO")), \
                patch("socket.socket", side_effect=AssertionError("unexpected network IO")):
            run = extractor.extract(source.evidence_id, **self.context)
        self.assertEqual(run.abstentions[0].reason, "unsupported_claim_type")
        literal = self.source("Synthetic reports cap.*")
        self.assertEqual(len(extractor.extract(literal.evidence_id, **self.context).claim_ids), 1)


class ExtractionContractTests(unittest.TestCase):
    def run_record(self):
        return ExtractionRun(
            "run", "source", "rules", "A" * 64, (),
            (ExtractionAbstention(EvidenceSpan("source", 0, 4, "text"), "unsupported"),),
            timestamp(1), timestamp(1), timestamp(1), "extractor-v1", "ontology-v1", "snapshot-v1",
        )

    def test_frozen_tuple_hash_and_nonempty_outcomes(self):
        run = self.run_record()
        self.assertEqual(run.rules_content_hash, "a" * 64)
        with self.assertRaises(FrozenInstanceError):
            run.run_id = "other"
        for changes in ({"claim_ids": []}, {"abstentions": []}, {"abstentions": ()},
                        {"claim_ids": ("x", "x")}, {"rules_content_hash": "g" * 64},
                        {"rules_content_hash": 1}, {"run_id": "\ud800"},
                        {"abstentions": run.abstentions * 2},
                        {"abstentions": (ExtractionAbstention(EvidenceSpan("other", 0, 4, "text"), "x"),)},
                        {"generated_at": timestamp(1) - timedelta(seconds=1)}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(run, **changes)

    def test_abstention_and_lineage_validate_types(self):
        with self.assertRaises(ValueError):
            ExtractionAbstention("span", "reason")
        with self.assertRaises(ValueError):
            ExtractionAbstention(EvidenceSpan("source", 0, 4, "text"), " ")
        for start in (-1, True, 0.0, "0"):
            with self.subTest(start=start), self.assertRaises(ValueError):
                ExtractionLineage(start, "family", "parent", LineageRelation.UPDATE)
        for relation in ("update", LineageRelation.SYNDICATION, None):
            with self.subTest(relation=relation), self.assertRaises(ValueError):
                ExtractionLineage(0, "family", "parent", relation)


class ExtractionEvaluationTests(unittest.TestCase):
    def test_frozen_example_reports_separate_metrics_and_unmet_gate(self):
        path = ROOT / "examples/extraction_evaluation.py"
        spec = importlib.util.spec_from_file_location("extraction_evaluation", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        report = module.run_evaluation()
        self.assertEqual(report["counts"], {
            "source_lines": 16, "gold_claims": 9, "emitted_claims": 6,
            "true_positive_types_and_spans": 6, "abstained_lines": 10,
        })
        self.assertEqual(report["metrics"]["type_span_precision"], 1.0)
        self.assertAlmostEqual(report["metrics"]["type_span_recall"], 2 / 3)
        self.assertEqual(report["metrics"]["line_coverage"], 6 / 16)
        self.assertFalse(report["real_data_release_gate_met"])
        optimized = subprocess.run([sys.executable, "-O", str(path)], cwd=ROOT,
                                   capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(optimized.stdout), report)


if __name__ == "__main__":
    unittest.main()
