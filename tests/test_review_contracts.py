from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta, timezone
import unittest
from zoneinfo import ZoneInfo

from causal_investment_engine import (
    ResearchReview, ReviewDecision, ReviewRole, ReviewService, ReviewTargetType,
)


T = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)


def review(**changes):
    values = dict(
        review_id="review-1", target_type=ReviewTargetType.CLAIM, target_id="claim-1",
        decision=ReviewDecision.ACCEPT, reviewer_id="synthetic-reviewer-1", role=ReviewRole.REVIEW,
        rationale="The synthetic claim matches its supplied label.", evidence_ids=("evidence-1",),
        information_cutoff=T, generated_at=T + timedelta(minutes=1),
        available_to_model_at=T + timedelta(minutes=2), method_version="manual-guide-v1",
        model_version="not_applicable_no_model", prompt_version="not_applicable_no_prompt",
        ontology_version="synthetic-v1", data_snapshot_id="fixture-v1",
    )
    values.update(changes)
    return ResearchReview(**values)


class ReviewContractTests(unittest.TestCase):
    def test_decisions_and_targets_are_explicit_enum_values(self):
        for decision in ReviewDecision:
            for target in ReviewTargetType:
                record = review(decision=decision, target_type=target)
                self.assertIs(record.decision, decision)
                self.assertIs(record.target_type, target)
        for field, value in (("decision", "accept"), ("target_type", "claim"), ("role", "review")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                review(**{field: value})

    def test_review_is_immutable_and_supersession_keeps_original(self):
        original = review()
        with self.assertRaises(FrozenInstanceError):
            original.decision = ReviewDecision.REJECT
        updated = replace(original, review_id="review-2", supersedes_review_id=original.review_id,
                          decision=ReviewDecision.REJECT)
        self.assertIs(original.decision, ReviewDecision.ACCEPT)
        self.assertIs(updated.decision, ReviewDecision.REJECT)

    def test_required_text_and_provenance_are_nonblank_utf8(self):
        for field in ("review_id", "target_id", "reviewer_id", "rationale", "method_version",
                      "model_version", "prompt_version", "ontology_version", "data_snapshot_id"):
            for value in (None, True, " ", "\ud800"):
                with self.subTest(field=field, value=repr(value)), self.assertRaises(ValueError):
                    review(**{field: value})
        rationale = "  Synthetic rationale: e\u0301\r\n🧪  "
        self.assertEqual(review(rationale=rationale).rationale, rationale)

    def test_evidence_is_nonempty_unique_immutable_and_sorted(self):
        self.assertEqual(review(evidence_ids=("z", "a")).evidence_ids, ("a", "z"))
        for value in ((), [], ["evidence-1"], ("a", "a"), (" ",), (1,), ("\ud800",)):
            with self.subTest(value=repr(value)), self.assertRaises(ValueError):
                review(evidence_ids=value)

    def test_adjudication_requires_distinct_basis_ids_and_review_role_has_none(self):
        record = review(role=ReviewRole.ADJUDICATION, basis_review_ids=("b", "a"))
        self.assertEqual(record.basis_review_ids, ("a", "b"))
        for basis in ((), ("a",), ("a", "a"), ["a", "b"], ("a", "review-1")):
            with self.subTest(basis=basis), self.assertRaises(ValueError):
                review(role=ReviewRole.ADJUDICATION, basis_review_ids=basis)
        with self.assertRaises(ValueError):
            review(basis_review_ids=("a", "b"))

    def test_supersession_requires_valid_nonself_identifier(self):
        for value in ("review-1", " ", 1, "\ud800"):
            with self.subTest(value=repr(value)), self.assertRaises(ValueError):
                review(supersedes_review_id=value)

    def test_timestamp_inputs_are_aware_and_ordered(self):
        for field in ("information_cutoff", "generated_at", "available_to_model_at"):
            for value in (None, "today", T.replace(tzinfo=None)):
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    review(**{field: value})
        with self.assertRaises(ValueError):
            review(generated_at=T - timedelta(microseconds=1))
        with self.assertRaises(ValueError):
            review(available_to_model_at=T)
        self.assertEqual(review(generated_at=T, available_to_model_at=T).generated_at, T)

    def test_timestamp_order_uses_absolute_instants_across_dst_fold(self):
        zone = ZoneInfo("America/New_York")
        first = datetime(2026, 11, 1, 1, 45, tzinfo=zone, fold=0)
        later = datetime(2026, 11, 1, 1, 15, tzinfo=zone, fold=1)
        record = review(information_cutoff=first, generated_at=later, available_to_model_at=later)
        self.assertEqual(record.generated_at - record.information_cutoff, timedelta(minutes=30))
        self.assertIs(record.generated_at.tzinfo, timezone.utc)
        with self.assertRaises(ValueError):
            review(information_cutoff=later, generated_at=first, available_to_model_at=later)

    def test_service_validates_complete_tuple_before_repository(self):
        class Recorder:
            def __init__(self):
                self.calls = []

            def append_reviews(self, records):
                self.calls.append(records)
                return records

        repository = Recorder()
        service = ReviewService(repository)
        for values in ((), [], [review()], (None,), (review(), review())):
            with self.subTest(values=values), self.assertRaises(ValueError):
                service.submit(values)
        self.assertEqual(repository.calls, [])
        self.assertEqual(service.submit((review(),)), (review(),))
        self.assertEqual(repository.calls, [(review(),)])


if __name__ == "__main__":
    unittest.main()
