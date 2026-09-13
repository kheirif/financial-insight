from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
import sqlite3
import tempfile
from threading import Barrier
import unittest

from causal_investment_engine import (
    EvidenceSpan, ExtractionAbstention, ExtractionRun, ResearchReview,
    ReviewDecision, ReviewRole, ReviewTargetType, SQLiteResearchRepository,
)
from causal_investment_engine.repository import (
    ImmutableRecordConflict, PointInTimeIntegrityError, ReferentialIntegrityError,
)
from factories import make_edge, make_event, make_evidence, timestamp
from test_claim_repository import CONTENT, make_claim, make_span, seed_claim_evidence
from test_entity_repository import make_entity, make_mention, seed_entity_claims


def make_review(review_id: str = "review-1", **changes) -> ResearchReview:
    values = dict(
        review_id=review_id, target_type=ReviewTargetType.CLAIM, target_id="claim-1",
        decision=ReviewDecision.ACCEPT, reviewer_id="synthetic-reviewer-1", role=ReviewRole.REVIEW,
        rationale="Synthetic review cites the preserved statement.", evidence_ids=("evidence-1",),
        information_cutoff=timestamp(1, 20), generated_at=timestamp(1, 21),
        available_to_model_at=timestamp(1, 22), method_version="synthetic-review-guide-v1",
        model_version="manual-review-v1", prompt_version="not_applicable_manual_review",
        ontology_version="synthetic-ontology-v1", data_snapshot_id="synthetic-snapshot-v1",
    )
    values.update(changes)
    return ResearchReview(**values)


def seed_review_targets(repo: SQLiteResearchRepository) -> None:
    seed_entity_claims(repo)
    repo.append_entity_definition(make_entity())
    repo.append_claim_mention(make_mention())
    repo.append_event(make_event("event-1", ("evidence-1",)))
    repo.append_causal_edge(make_edge())


RULES_CONTENT = "Synthetic frozen rules fixture; storage tests do not execute this text."


def seed_extraction_evidence(repo: SQLiteResearchRepository) -> None:
    seed_claim_evidence(repo)
    repo.append_evidence(make_evidence("rules-1", content=RULES_CONTENT, family_id="rules"))


def make_run(run_id: str = "run-1", **changes) -> ExtractionRun:
    values = dict(
        run_id=run_id, evidence_id="evidence-1", rules_evidence_id="rules-1",
        rules_content_hash=make_evidence("rules", content=RULES_CONTENT).content_hash,
        claim_ids=("extracted-1",), abstentions=(), information_cutoff=timestamp(1, 13),
        generated_at=timestamp(1, 14), available_to_model_at=timestamp(1, 15),
        extractor_version="deterministic-rules-v1:storage-fixture", ontology_version="synthetic-ontology-v1",
        data_snapshot_id="synthetic-snapshot-v1",
    )
    values.update(changes)
    return ExtractionRun(**values)


def make_run_claim(claim_id: str = "extracted-1", **changes):
    values = dict(
        claim_family_id=claim_id + "-family", extractor_version=make_run().extractor_version,
        model_version="deterministic-rules-v1", prompt_version="not_applicable_no_prompt",
    )
    values.update(changes)
    return make_claim(claim_id, **values)


class ReviewRepositoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = SQLiteResearchRepository()
        self.addCleanup(self.repo.close)
        seed_review_targets(self.repo)

    def test_all_target_types_round_trip_reopen_without_changing_targets(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "reviews.sqlite3"
            records = tuple(make_review(kind.value, target_type=kind, target_id=identifier)
                            for kind, identifier in ((ReviewTargetType.CLAIM, "claim-1"),
                                                     (ReviewTargetType.MENTION, "mention-1"),
                                                     (ReviewTargetType.CAUSAL_EDGE, "edge-1")))
            with SQLiteResearchRepository(database) as repo:
                seed_review_targets(repo)
                before = repo.get_claim("claim-1"), repo.get_claim_mention("mention-1"), repo.list_causal_edges()
                self.assertTrue(all(result.inserted for result in repo.append_reviews(records)))
                self.assertEqual(before, (repo.get_claim("claim-1"), repo.get_claim_mention("mention-1"),
                                          repo.list_causal_edges()))
            with SQLiteResearchRepository(database) as repo:
                for record in records:
                    self.assertEqual(repo.get_review(record.review_id), record)
                    self.assertFalse(repo.append_review(record).inserted)
                self.assertEqual(repo.list_reviews(), tuple(sorted(records, key=lambda r: r.review_id)))

    def test_review_visibility_uses_own_availability_inclusive(self) -> None:
        record = make_review()
        self.repo.append_review(record)
        for cutoff in (record.information_cutoff, record.generated_at,
                       record.available_to_model_at - timedelta(microseconds=1)):
            self.assertIsNone(self.repo.get_review(record.review_id, as_of=cutoff))
            self.assertEqual(self.repo.list_reviews(as_of=cutoff), ())
        self.assertEqual(self.repo.get_review(record.review_id, as_of=record.available_to_model_at), record)

    def test_missing_or_future_targets_are_rejected_at_cutoff(self) -> None:
        for kind, identifier, available in (
            (ReviewTargetType.CLAIM, "claim-1", timestamp(1, 15)),
            (ReviewTargetType.MENTION, "mention-1", timestamp(1, 18)),
            (ReviewTargetType.CAUSAL_EDGE, "edge-1", timestamp(1, 13, 5)),
        ):
            with self.subTest(kind=kind), self.assertRaises(ReferentialIntegrityError):
                self.repo.append_review(make_review(target_type=kind, target_id="missing"))
            record = make_review(kind.value, target_type=kind, target_id=identifier,
                                 information_cutoff=available - timedelta(microseconds=1))
            with self.subTest(kind=kind), self.assertRaises(PointInTimeIntegrityError):
                self.repo.append_review(record)
            self.assertTrue(self.repo.append_review(replace(record, information_cutoff=available)).inserted)

    def test_review_evidence_is_canonical_and_visible_at_cutoff(self) -> None:
        original = self.repo.get_evidence("evidence-1")
        self.repo.append_evidence(replace(original, evidence_id="alias"))
        self.repo.append_evidence(replace(make_evidence("future", family_id="future", available_at=timestamp(2)),
                                          first_published_at=timestamp(1)))
        for identifier in ("missing", "alias"):
            with self.subTest(identifier=identifier), self.assertRaises(ReferentialIntegrityError):
                self.repo.append_review(make_review(evidence_ids=(identifier,)))
        with self.assertRaises(PointInTimeIntegrityError):
            self.repo.append_review(make_review(evidence_ids=("future",), generated_at=timestamp(3),
                                                available_to_model_at=timestamp(3)))
        self.assertEqual(self.repo.list_reviews(), ())

    def test_review_scope_is_unique_linear_and_cannot_be_retargeted(self) -> None:
        root = make_review()
        self.repo.append_review(root)
        with self.assertRaises(ImmutableRecordConflict):
            self.repo.append_review(replace(root, review_id="other-root"))
        with self.assertRaises(ImmutableRecordConflict):
            self.repo.append_review(replace(root, rationale="Different rationale"))
        child = replace(root, review_id="child", decision=ReviewDecision.REJECT,
                        information_cutoff=timestamp(2), generated_at=timestamp(2),
                        available_to_model_at=timestamp(2), supersedes_review_id=root.review_id)
        for changes in ({"supersedes_review_id": "missing"}, {"reviewer_id": "other"},
                        {"target_type": ReviewTargetType.MENTION, "target_id": "mention-1"}):
            with self.subTest(changes=changes), self.assertRaises(ReferentialIntegrityError):
                self.repo.append_review(replace(child, **changes))
        with self.assertRaises(PointInTimeIntegrityError):
            self.repo.append_review(replace(child, information_cutoff=timestamp(1, 21)))
        self.repo.append_review(child)
        with self.assertRaises(ImmutableRecordConflict):
            self.repo.append_review(replace(child, review_id="fork"))
        self.assertEqual(self.repo.list_reviews(), (root, child))

    def test_active_projection_keeps_old_decision_until_superseder_available(self) -> None:
        root = make_review()
        child = replace(root, review_id="abstain", decision=ReviewDecision.ABSTAIN,
                        information_cutoff=timestamp(2), generated_at=timestamp(2, 13),
                        available_to_model_at=timestamp(2, 14), supersedes_review_id=root.review_id)
        self.repo.append_reviews((root, child))
        for cutoff in (child.information_cutoff, child.generated_at,
                       child.available_to_model_at - timedelta(microseconds=1)):
            self.assertEqual(self.repo.list_reviews(as_of=cutoff, active_only=True), (root,))
        self.assertEqual(self.repo.list_reviews(as_of=child.available_to_model_at, active_only=True), (child,))
        self.assertEqual(self.repo.get_review(root.review_id), root)
        self.assertFalse(self.repo.append_review(root).inserted)

    def test_equal_time_supersession_uses_lineage_not_lexical_id(self) -> None:
        root = make_review("z-root", information_cutoff=timestamp(1, 22),
                           generated_at=timestamp(1, 22), available_to_model_at=timestamp(1, 22))
        child = replace(root, review_id="a-child", supersedes_review_id=root.review_id)
        self.repo.append_reviews((root, child))
        self.assertEqual(self.repo.list_reviews(active_only=True, as_of=root.available_to_model_at), (child,))

    def test_adjudication_preserves_explicit_decision_and_pinned_older_basis(self) -> None:
        first, second = make_review("first"), make_review("second", reviewer_id="reviewer-2")
        second_later = replace(second, review_id="second-later", decision=ReviewDecision.REJECT,
                               information_cutoff=timestamp(2), generated_at=timestamp(2),
                               available_to_model_at=timestamp(2), supersedes_review_id=second.review_id)
        adjudication = make_review("adjudication", reviewer_id="adjudicator", role=ReviewRole.ADJUDICATION,
                                    basis_review_ids=(first.review_id, second.review_id),
                                    decision=ReviewDecision.ABSTAIN, information_cutoff=timestamp(3),
                                    generated_at=timestamp(3), available_to_model_at=timestamp(3))
        self.repo.append_reviews((first, second, second_later, adjudication))
        self.assertEqual(self.repo.get_review(adjudication.review_id), adjudication)
        self.assertEqual(self.repo.get_claim("claim-1"), make_claim())

    def test_adjudication_rejects_same_reviewer_multiple_versions_and_wrong_target_basis(self) -> None:
        first = make_review("first")
        next_version = replace(first, review_id="next", supersedes_review_id=first.review_id,
                               information_cutoff=timestamp(2), generated_at=timestamp(2), available_to_model_at=timestamp(2))
        wrong_target = make_review("wrong-target", target_type=ReviewTargetType.MENTION,
                                    target_id="mention-1", reviewer_id="other")
        self.repo.append_reviews((first, next_version, wrong_target))
        for basis in (("first", "next"), ("first", "wrong-target"), ("first", "missing")):
            with self.subTest(basis=basis), self.assertRaises(ReferentialIntegrityError):
                self.repo.append_review(make_review("adjudication", role=ReviewRole.ADJUDICATION,
                                                     reviewer_id="adjudicator", basis_review_ids=basis,
                                                     information_cutoff=timestamp(3), generated_at=timestamp(3),
                                                     available_to_model_at=timestamp(3)))

    def test_adjudication_basis_must_be_visible_at_cutoff_not_generation(self) -> None:
        first, second = make_review("first"), make_review("second", reviewer_id="other",
                                                                       available_to_model_at=timestamp(2))
        self.repo.append_reviews((first, second))
        adjudication = make_review("adjudication", role=ReviewRole.ADJUDICATION, reviewer_id="adjudicator",
                                    basis_review_ids=("first", "second"), information_cutoff=timestamp(1, 23),
                                    generated_at=timestamp(3), available_to_model_at=timestamp(3))
        with self.assertRaises(PointInTimeIntegrityError):
            self.repo.append_review(adjudication)
        self.assertTrue(self.repo.append_review(replace(adjudication, information_cutoff=timestamp(2))).inserted)

    def test_filters_require_typed_target_scope_and_preserve_parallel_reviewers(self) -> None:
        claim = make_review()
        second = make_review("second", reviewer_id="other")
        mention = make_review("mention", target_type=ReviewTargetType.MENTION, target_id="mention-1")
        self.repo.append_reviews((claim, second, mention))
        self.assertEqual(self.repo.list_reviews(target_type=ReviewTargetType.CLAIM), (claim, second))
        self.assertEqual(self.repo.list_reviews(target_type=ReviewTargetType.MENTION, target_id="mention-1"), (mention,))
        self.assertEqual(self.repo.list_reviews(target_type=ReviewTargetType.CLAIM, target_id="missing"), ())
        self.assertIsNone(self.repo.get_review("missing"))
        for kwargs in ({"target_id": "claim-1"}, {"target_type": "claim"},
                       {"target_type": ReviewTargetType.CLAIM, "target_id": ""}, {"active_only": 1}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.repo.list_reviews(**kwargs)
        for cutoff in (timestamp(1).replace(tzinfo=None), "today", 1):
            with self.subTest(cutoff=cutoff), self.assertRaises(ValueError):
                self.repo.get_review("missing", as_of=cutoff)
            with self.subTest(cutoff=cutoff), self.assertRaises(ValueError):
                self.repo.list_reviews(as_of=cutoff)

    def test_batches_are_atomic_typed_nonempty_unique_and_parent_ordered(self) -> None:
        root = make_review()
        for values in ((), [root], (root, root), (root, object())):
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.repo.append_reviews(values)
        with self.assertRaises(ReferentialIntegrityError):
            self.repo.append_reviews((root, make_review("bad", target_id="missing")))
        self.assertEqual(self.repo.list_reviews(), ())
        child = replace(root, review_id="child", supersedes_review_id=root.review_id,
                        information_cutoff=timestamp(2), generated_at=timestamp(2), available_to_model_at=timestamp(2))
        with self.assertRaises(ReferentialIntegrityError):
            self.repo.append_reviews((child, root))
        self.assertEqual(self.repo.list_reviews(), ())
        self.repo.append_review(root)
        self.assertEqual(tuple(result.inserted for result in self.repo.append_reviews((root, child))), (False, True))

    def test_review_success_and_failure_preserve_caller_transaction(self) -> None:
        connection = self.repo._connection
        connection.execute("CREATE TABLE caller_records (value TEXT)")
        connection.execute("INSERT INTO caller_records VALUES ('pending')")
        self.repo.append_review(make_review())
        with self.assertRaises(ReferentialIntegrityError):
            self.repo.append_reviews((make_review("second", reviewer_id="second"),
                                     make_review("bad", target_id="missing")))
        self.assertTrue(connection.in_transaction)
        self.assertEqual(len(self.repo.list_reviews()), 1)
        connection.rollback()
        self.assertEqual(self.repo.list_reviews(), ())
        self.assertEqual(list(connection.execute("SELECT * FROM caller_records")), [])


class ExtractionRunRepositoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = SQLiteResearchRepository()
        self.addCleanup(self.repo.close)
        seed_extraction_evidence(self.repo)

    def test_run_claims_and_abstentions_round_trip_reopen_in_source_order(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "extractions.sqlite3"
            claims = (make_run_claim("z-first"), make_run_claim("a-second", spans=(make_span(quote="Tail survives."),)))
            run = make_run(claim_ids=tuple(claim.claim_id for claim in claims), abstentions=(
                ExtractionAbstention(make_span(quote="café 🚀"), "Synthetic unsupported text"),
                ExtractionAbstention(make_span(quote="\x00 Tail"), "Synthetic null-delimited fragment"),
            ))
            with SQLiteResearchRepository(database) as repo:
                seed_extraction_evidence(repo)
                self.assertTrue(repo.append_extraction_run(run, claims).inserted)
            with SQLiteResearchRepository(database) as repo:
                self.assertEqual(repo.get_extraction_run(run.run_id), run)
                self.assertEqual(repo.list_extraction_runs(), (run,))
                self.assertEqual(tuple(repo.get_claim(identifier) for identifier in run.claim_ids), claims)
                self.assertFalse(repo.append_extraction_run(run, claims).inserted)

    def test_abstention_only_run_persists_without_claims(self) -> None:
        run = make_run(claim_ids=(), abstentions=(ExtractionAbstention(make_span(), "unsupported"),))
        self.repo.append_extraction_run(run, ())
        self.assertEqual(self.repo.list_claims(), ())
        self.assertEqual(self.repo.get_extraction_run(run.run_id), run)
        self.assertFalse(self.repo.append_extraction_run(run, ()).inserted)

    def test_run_and_claims_become_visible_only_at_own_availability(self) -> None:
        run = make_run()
        self.repo.append_extraction_run(run, (make_run_claim(),))
        for cutoff in (run.information_cutoff, run.generated_at,
                       run.available_to_model_at - timedelta(microseconds=1)):
            self.assertIsNone(self.repo.get_extraction_run(run.run_id, as_of=cutoff))
            self.assertEqual(self.repo.list_extraction_runs(as_of=cutoff), ())
            self.assertEqual(self.repo.list_claims(as_of=cutoff), ())
        self.assertEqual(self.repo.get_extraction_run(run.run_id, as_of=run.available_to_model_at), run)

    def test_extraction_source_and_rules_require_canonical_visible_evidence_and_exact_hash(self) -> None:
        run = make_run()
        for identifier in ("evidence-1", "rules-1"):
            original = self.repo.get_evidence(identifier)
            self.repo.append_evidence(replace(original, evidence_id=identifier + "-alias"))
        future = replace(make_evidence("future", content=RULES_CONTENT, family_id="future", available_at=timestamp(2)),
                         first_published_at=timestamp(1))
        self.repo.append_evidence(future)
        for changes in ({"rules_evidence_id": "missing"}, {"rules_evidence_id": "rules-1-alias"},
                        {"rules_content_hash": "0" * 64}):
            with self.subTest(changes=changes), self.assertRaises(ReferentialIntegrityError):
                self.repo.append_extraction_run(replace(run, **changes), (make_run_claim(),))
        for identifier in ("missing", "evidence-1-alias"):
            with self.subTest(source=identifier), self.assertRaises(ReferentialIntegrityError):
                self.repo.append_extraction_run(make_run(evidence_id=identifier), (make_run_claim(
                    spans=(replace(make_span(), evidence_id=identifier),)
                ),))
        with self.assertRaises(PointInTimeIntegrityError):
            self.repo.append_extraction_run(replace(run, rules_evidence_id="future"), (make_run_claim(),))
        self.assertEqual(self.repo.list_claims(), ())
        self.assertEqual(self.repo.list_extraction_runs(), ())

    def test_extraction_rejects_future_source_despite_old_publication(self) -> None:
        future = replace(make_evidence("future", content=CONTENT, family_id="future", available_at=timestamp(2)),
                         first_published_at=timestamp(1))
        self.repo.append_evidence(future)
        with self.assertRaises(PointInTimeIntegrityError):
            self.repo.append_extraction_run(make_run(evidence_id="future"), (make_run_claim(
                spans=(make_span("future"),)
            ),))

    def test_extraction_rejects_claim_id_order_context_model_prompt_and_source_mismatches(self) -> None:
        run, claim = make_run(), make_run_claim()
        for changes in ({"information_cutoff": timestamp(1, 12)}, {"generated_at": timestamp(1, 13)},
                        {"available_to_model_at": timestamp(1, 16)}, {"extractor_version": "other"},
                        {"ontology_version": "other"}, {"data_snapshot_id": "other"},
                        {"model_version": "other"}, {"prompt_version": "other"},
                        {"spans": (make_span("rules-1"),)}):
            with self.subTest(changes=changes), self.assertRaises(ReferentialIntegrityError):
                self.repo.append_extraction_run(run, (replace(claim, **changes),))
        for claims in ((), (make_run_claim("different-id"),)):
            with self.subTest(claims=claims), self.assertRaises(ReferentialIntegrityError):
                self.repo.append_extraction_run(run, claims)
        second = make_run_claim("second")
        with self.assertRaises(ReferentialIntegrityError):
            self.repo.append_extraction_run(replace(run, claim_ids=(claim.claim_id, second.claim_id)), (second, claim))
        self.assertEqual(self.repo.list_claims(), ())

    def test_abstention_locations_must_match_exact_stored_text(self) -> None:
        span = make_span()
        for bad_span in (replace(span, quote="Output is 99."),
                         replace(span, start=span.start + 1, end=span.end + 1),
                         EvidenceSpan("evidence-1", len(CONTENT), len(CONTENT) + 4, "Tail")):
            run = make_run(claim_ids=(), abstentions=(ExtractionAbstention(bad_span, "unsupported"),))
            with self.subTest(span=bad_span), self.assertRaises(ReferentialIntegrityError):
                self.repo.append_extraction_run(run, ())
        self.assertEqual(self.repo.list_extraction_runs(), ())

    def test_exact_retry_cannot_hide_changed_claim_payload_under_same_ids(self) -> None:
        run, claim = make_run(), make_run_claim()
        self.repo.append_extraction_run(run, (claim,))
        for changes in ({"statement": "A changed statement"}, {"spans": (make_span(quote="Synthetic"),)}):
            with self.subTest(changes=changes), self.assertRaises(ImmutableRecordConflict):
                self.repo.append_extraction_run(run, (replace(claim, **changes),))
        with self.assertRaises(ImmutableRecordConflict):
            self.repo.append_extraction_run(replace(run, abstentions=(ExtractionAbstention(make_span(), "changed"),)),
                                            (claim,))
        self.assertEqual(self.repo.get_extraction_run(run.run_id), run)
        self.assertEqual(self.repo.get_claim(claim.claim_id), claim)

    def test_late_claim_failure_rolls_back_valid_claim_prefix_and_run(self) -> None:
        first, bad = make_run_claim(), make_run_claim("bad", spans=(replace(make_span(), quote="Output is 99."),))
        with self.assertRaises(ReferentialIntegrityError):
            self.repo.append_extraction_run(make_run(claim_ids=(first.claim_id, bad.claim_id)), (first, bad))
        self.assertEqual(self.repo.list_claims(), ())
        self.assertEqual(self.repo.list_extraction_runs(), ())

    def test_failed_final_run_insert_rolls_back_claims_and_preserves_caller_work(self) -> None:
        for nested in (False, True):
            with self.subTest(nested=nested), SQLiteResearchRepository() as repo:
                seed_extraction_evidence(repo)
                connection = repo._connection
                connection.execute("CREATE TABLE caller_records (value TEXT)")
                if nested:
                    connection.execute("INSERT INTO caller_records VALUES ('pending')")

                def deny_run(action, table, column, database, trigger):
                    if action == sqlite3.SQLITE_INSERT and table == "extraction_runs":
                        return sqlite3.SQLITE_DENY
                    return sqlite3.SQLITE_OK

                connection.set_authorizer(deny_run)
                try:
                    with self.assertRaises(sqlite3.DatabaseError):
                        repo.append_extraction_run(make_run(), (make_run_claim(),))
                finally:
                    connection.set_authorizer(None)
                self.assertEqual(repo.list_claims(), ())
                self.assertEqual(repo.list_extraction_runs(), ())
                self.assertEqual(connection.in_transaction, nested)
                if nested:
                    self.assertEqual([row[0] for row in connection.execute("SELECT * FROM caller_records")], ["pending"])
                repo.append_extraction_run(make_run(), (make_run_claim(),))
                self.assertEqual(connection.in_transaction, nested)
                if nested:
                    connection.rollback()
                    self.assertEqual(repo.list_claims(), ())
                    self.assertEqual(repo.list_extraction_runs(), ())

    def test_extraction_queries_and_inputs_validate_unknown_and_invalid_values(self) -> None:
        self.assertIsNone(self.repo.get_extraction_run("missing"))
        self.assertEqual(self.repo.list_extraction_runs(), ())
        for value in ("", " ", 1):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.repo.get_extraction_run(value)
        for cutoff in (timestamp(1).replace(tzinfo=None), "today", 1):
            with self.subTest(cutoff=cutoff), self.assertRaises(ValueError):
                self.repo.get_extraction_run("missing", as_of=cutoff)
            with self.subTest(cutoff=cutoff), self.assertRaises(ValueError):
                self.repo.list_extraction_runs(as_of=cutoff)
        with self.assertRaises(ValueError):
            self.repo.append_extraction_run(object(), ())
        for claims in ([make_run_claim()], (object(),)):
            with self.subTest(claims=claims), self.assertRaises(ValueError):
                self.repo.append_extraction_run(make_run(), claims)


class ReviewExtractionConcurrencyTests(unittest.TestCase):
    def test_concurrent_review_retries_and_competing_supersessions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "reviews.sqlite3"
            with SQLiteResearchRepository(database) as repo:
                seed_review_targets(repo)
            barrier = Barrier(2)

            def append_root(_):
                with SQLiteResearchRepository(database) as repo:
                    barrier.wait(timeout=10)
                    return repo.append_review(make_review()).inserted

            with ThreadPoolExecutor(max_workers=2) as executor:
                self.assertEqual(sorted(executor.map(append_root, range(2))), [False, True])

            def append_revision(index):
                with SQLiteResearchRepository(database) as repo:
                    barrier.wait(timeout=10)
                    try:
                        return repo.append_review(make_review(
                            f"revision-{index}", supersedes_review_id="review-1", information_cutoff=timestamp(2),
                            generated_at=timestamp(2), available_to_model_at=timestamp(2),
                        )).inserted
                    except ImmutableRecordConflict:
                        return False

            with ThreadPoolExecutor(max_workers=2) as executor:
                self.assertEqual(sorted(executor.map(append_revision, range(2))), [False, True])

    def test_concurrent_extraction_retries_insert_one_complete_run(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "runs.sqlite3"
            with SQLiteResearchRepository(database) as repo:
                seed_extraction_evidence(repo)
            barrier = Barrier(2)

            def append_run(_):
                with SQLiteResearchRepository(database) as repo:
                    barrier.wait(timeout=10)
                    return repo.append_extraction_run(make_run(), (make_run_claim(),)).inserted

            with ThreadPoolExecutor(max_workers=2) as executor:
                self.assertEqual(sorted(executor.map(append_run, range(2))), [False, True])
            with SQLiteResearchRepository(database) as repo:
                self.assertEqual(len(repo.list_extraction_runs()), 1)
                self.assertEqual(len(repo.list_claims()), 1)


if __name__ == "__main__":
    unittest.main()
