from dataclasses import replace
from datetime import timedelta
import importlib.util
from pathlib import Path
import sqlite3
import tempfile
import unittest

from causal_investment_engine import EvidenceStatus, LineageRelation, MentionStatus, ReviewDecision, ReviewRole
from causal_investment_engine.repository import (
    ImmutableRecordConflict, PointInTimeIntegrityError, ReferentialIntegrityError,
    SQLiteResearchRepository,
)


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "temporal_graph_fixture", ROOT / "examples/temporal_graph_assembly.py"
)
FIXTURE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FIXTURE)


class EventAssemblyRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.repo = SQLiteResearchRepository()
        self.addCleanup(self.repo.close)
        self.event, self.assembly = FIXTURE.prepare_assembly(self.repo)

    def assert_unwritten(self):
        self.assertIsNone(self.repo.get_event(self.event.event_id))
        self.assertEqual(self.repo.list_event_assemblies(), ())

    def test_visibility_is_inclusive_on_model_availability_and_retry_checks_event_payload(self):
        record = self.assembly
        self.assertTrue(self.repo.append_event_assembly(self.event, record).inserted)
        for cutoff in (record.information_cutoff, record.generated_at,
                       record.available_to_model_at - timedelta(microseconds=1)):
            self.assertIsNone(self.repo.get_event_assembly(record.assembly_id, as_of=cutoff))
            self.assertEqual(self.repo.list_event_assemblies(as_of=cutoff), ())
            self.assertIsNone(self.repo.get_event(record.event_id, as_of=cutoff))
        self.assertEqual(self.repo.get_event_assembly(record.assembly_id,
                                                     as_of=record.available_to_model_at), record)
        self.assertEqual(self.repo.list_event_assemblies(as_of=record.available_to_model_at), (record,))
        self.assertFalse(self.repo.append_event_assembly(self.event, record).inserted)
        with self.assertRaises(ImmutableRecordConflict):
            self.repo.append_event_assembly(replace(self.event, summary="Changed supplied summary"), record)
        with self.assertRaises(ImmutableRecordConflict):
            self.repo.append_event_assembly(self.event, replace(record, method_version="changed"))
        self.assertEqual(self.repo.get_event(self.event.event_id), self.event)

    def test_existing_event_cannot_acquire_new_assembly_provenance(self):
        self.repo.append_event(self.event)
        with self.assertRaises(ImmutableRecordConflict):
            self.repo.append_event_assembly(self.event, self.assembly)
        self.assertEqual(self.repo.list_event_assemblies(), ())
        self.assertEqual(self.repo.get_event(self.event.event_id), self.event)

    def test_missing_pins_reject_without_writing_the_event(self):
        for field in ("claim_ids", "mention_ids", "entity_version_ids", "review_ids", "evidence_ids"):
            with self.subTest(field=field), self.assertRaises(ReferentialIntegrityError):
                self.repo.append_event_assembly(self.event, replace(self.assembly, **{field: ("missing",)}))
            self.assert_unwritten()

    def test_future_claim_is_rejected_at_cutoff_even_when_generated_before_event_availability(self):
        original = self.repo.get_claim(self.assembly.claim_ids[0])
        future = replace(original, claim_id="future-claim", claim_family_id="future-claim-family",
                         available_to_model_at=self.assembly.generated_at)
        self.repo.append_claim(future)
        with self.assertRaises(PointInTimeIntegrityError):
            self.repo.append_event_assembly(self.event, replace(self.assembly, claim_ids=(future.claim_id,)))
        self.assert_unwritten()

    def test_future_mention_and_review_versions_are_rejected_at_cutoff(self):
        mention = self.repo.get_claim_mention(self.assembly.mention_ids[0])
        future_mention = replace(
            mention, mention_id="future-mention", supersedes_mention_id=mention.mention_id,
            information_cutoff=mention.available_to_model_at, generated_at=mention.available_to_model_at,
            available_to_model_at=self.assembly.generated_at,
        )
        self.repo.append_claim_mention(future_mention)
        review = self.repo.get_review(self.assembly.review_ids[0])
        future_review = replace(review, review_id="future-review", reviewer_id="another-reviewer",
                                available_to_model_at=self.assembly.generated_at)
        self.repo.append_review(future_review)
        for field, identifier in (("mention_ids", future_mention.mention_id),
                                  ("review_ids", future_review.review_id)):
            with self.subTest(field=field), self.assertRaises(PointInTimeIntegrityError):
                self.repo.append_event_assembly(self.event, replace(self.assembly, **{field: (identifier,)}))
            self.assert_unwritten()

    def test_parent_event_must_be_visible_by_assembly_cutoff(self):
        parent = replace(self.event, event_id="future-parent", available_to_model_at=self.assembly.generated_at)
        self.repo.append_event(parent)
        child = replace(self.event, parent_event_id=parent.event_id, lineage_relation=LineageRelation.UPDATE)
        with self.assertRaises(PointInTimeIntegrityError):
            self.repo.append_event_assembly(child, self.assembly)
        self.assert_unwritten()

    def test_event_type_status_entities_attribution_and_source_times_must_match_pins(self):
        for changes in (
            {"event_type": "another_event_type"}, {"evidence_status": EvidenceStatus.CONFIRMED},
            {"entities": ("unrelated-identity",)}, {"source_name": "Uncited source"},
            {"first_published_at": self.event.first_published_at - timedelta(seconds=1)},
            {"retrieved_at": self.event.retrieved_at + timedelta(seconds=1)},
            {"event_id": "other-event"},
            {"available_to_model_at": self.assembly.available_to_model_at + timedelta(seconds=1)},
        ):
            with self.subTest(changes=changes), self.assertRaises(ReferentialIntegrityError):
                self.repo.append_event_assembly(replace(self.event, **changes), self.assembly)
            self.assert_unwritten()

    def test_evidence_closure_includes_entity_and_review_support_without_extraneous_evidence(self):
        reduced = tuple(value for value in self.assembly.evidence_ids if value != "temporal-review")
        source = self.repo.get_evidence("temporal-release")
        extra = replace(source, evidence_id="unrelated-evidence", document_family_id="unrelated-family")
        self.repo.append_evidence(extra)
        for identifiers in (reduced, self.assembly.evidence_ids + (extra.evidence_id,)):
            with self.subTest(identifiers=identifiers), self.assertRaises(ReferentialIntegrityError):
                self.repo.append_event_assembly(
                    replace(self.event, evidence_ids=identifiers), replace(self.assembly, evidence_ids=identifiers)
                )
            self.assert_unwritten()

    def test_ambiguous_mention_cannot_assemble_an_event(self):
        entity = self.repo.get_entity_version(self.assembly.entity_version_ids[0])
        other = replace(entity, entity_id="other-tool", entity_version_id="other-tool-v1")
        self.repo.append_entity_definition(other)
        mention = self.repo.get_claim_mention(self.assembly.mention_ids[0])
        ambiguous = replace(
            mention, mention_id="ambiguous-mention", supersedes_mention_id=mention.mention_id,
            status=MentionStatus.AMBIGUOUS, entity_version_ids=(entity.entity_version_id, other.entity_version_id),
            information_cutoff=mention.available_to_model_at, generated_at=mention.available_to_model_at,
            available_to_model_at=mention.available_to_model_at,
        )
        self.repo.append_claim_mention(ambiguous)
        with self.assertRaisesRegex(ReferentialIntegrityError, "resolve"):
            self.repo.append_event_assembly(
                replace(self.event, entities=(entity.entity_id, other.entity_id)),
                replace(self.assembly, mention_ids=(ambiguous.mention_id,),
                        entity_version_ids=ambiguous.entity_version_ids),
            )
        self.assert_unwritten()

    def test_rejected_review_is_preserved_without_changing_the_claim_status(self):
        original = self.repo.get_review(self.assembly.review_ids[0])
        rejected = replace(original, review_id="explicit-rejection", reviewer_id="rejecting-reviewer",
                           decision=ReviewDecision.REJECT)
        self.repo.append_review(rejected)
        assembly = replace(self.assembly, review_ids=(rejected.review_id,))
        self.repo.append_event_assembly(self.event, assembly)
        self.assertEqual(self.repo.get_event_assembly(assembly.assembly_id).review_ids, (rejected.review_id,))
        self.assertIs(self.repo.get_review(rejected.review_id).decision, ReviewDecision.REJECT)
        self.assertIs(self.repo.get_claim(assembly.claim_ids[0]).status, EvidenceStatus.REPORTED)

    def test_adjudication_closure_includes_evidence_from_its_exact_basis_reviews(self):
        source = self.repo.get_evidence("temporal-review")
        basis_evidence = replace(source, evidence_id="basis-only-evidence", document_family_id="basis-only-family")
        self.repo.append_evidence(basis_evidence)
        original = self.repo.get_review(self.assembly.review_ids[0])
        basis_review = replace(original, review_id="additional-basis-review", reviewer_id="another-reviewer",
                               evidence_ids=(basis_evidence.evidence_id,))
        self.repo.append_review(basis_review)
        cutoff = self.assembly.information_cutoff
        adjudication = replace(
            original, review_id="pinned-adjudication", reviewer_id="adjudicator", role=ReviewRole.ADJUDICATION,
            basis_review_ids=(original.review_id, basis_review.review_id), decision=ReviewDecision.ABSTAIN,
            information_cutoff=cutoff, generated_at=cutoff, available_to_model_at=cutoff,
        )
        self.repo.append_review(adjudication)
        incomplete = replace(self.assembly, review_ids=(adjudication.review_id,))
        with self.assertRaisesRegex(ReferentialIntegrityError, "evidence closure"):
            self.repo.append_event_assembly(self.event, incomplete)
        self.assert_unwritten()
        complete = replace(incomplete, evidence_ids=incomplete.evidence_ids + (basis_evidence.evidence_id,))
        event = replace(self.event, evidence_ids=complete.evidence_ids)
        self.assertTrue(self.repo.append_event_assembly(event, complete).inserted)
        self.assertEqual(self.repo.get_event_assembly(complete.assembly_id), complete)

    def test_late_assembly_insert_failure_rolls_back_event_and_preserves_caller_work(self):
        connection = self.repo._connection
        connection.execute("CREATE TABLE caller_records (value TEXT)")
        connection.execute("INSERT INTO caller_records VALUES ('pending')")

        def deny_assembly_insert(action, table, column, database, trigger):
            if action == sqlite3.SQLITE_INSERT and table == "event_assemblies":
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        connection.set_authorizer(deny_assembly_insert)
        try:
            with self.assertRaises(sqlite3.DatabaseError):
                self.repo.append_event_assembly(self.event, self.assembly)
        finally:
            connection.set_authorizer(None)
        self.assertTrue(connection.in_transaction)
        self.assert_unwritten()
        self.assertEqual([tuple(row) for row in connection.execute("SELECT * FROM caller_records")], [("pending",)])
        self.assertTrue(self.repo.append_event_assembly(self.event, self.assembly).inserted)
        connection.rollback()
        self.assert_unwritten()


class TemporalGraphRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.repo = SQLiteResearchRepository()
        self.addCleanup(self.repo.close)
        self.event, self.assembly = FIXTURE.prepare_assembly(self.repo)
        self.repo.append_event_assembly(self.event, self.assembly)
        self.graph = FIXTURE.prepare_graph(self.repo, self.assembly)

    def test_round_trip_reopen_visibility_and_immutable_retries(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "graph.sqlite3"
            with SQLiteResearchRepository(database) as repo:
                event, assembly = FIXTURE.prepare_assembly(repo)
                repo.append_event_assembly(event, assembly)
                graph = FIXTURE.prepare_graph(repo, assembly)
                self.assertTrue(repo.append_temporal_graph_snapshot(graph).inserted)
                for cutoff in (graph.information_cutoff, graph.generated_at,
                               graph.available_to_model_at - timedelta(microseconds=1)):
                    self.assertIsNone(repo.get_temporal_graph_snapshot(graph.snapshot_id, as_of=cutoff))
                    self.assertEqual(repo.list_temporal_graph_snapshots(as_of=cutoff), ())
                self.assertEqual(repo.list_temporal_graph_snapshots(as_of=graph.available_to_model_at), (graph,))
            with SQLiteResearchRepository(database) as repo:
                self.assertEqual(repo.get_event_assembly(assembly.assembly_id), assembly)
                self.assertEqual(repo.get_temporal_graph_snapshot(graph.snapshot_id,
                                                                 as_of=graph.available_to_model_at), graph)
                self.assertFalse(repo.append_event_assembly(event, assembly).inserted)
                self.assertFalse(repo.append_temporal_graph_snapshot(graph).inserted)
                with self.assertRaises(ImmutableRecordConflict):
                    repo.append_temporal_graph_snapshot(replace(graph, data_snapshot_id="changed"))

    def test_missing_graph_inputs_reject_without_persisting_a_snapshot(self):
        for changes in (
            {"assembly_id": "missing"}, {"edge_ids": ("missing",)},
            {"entity_version_ids": ("missing",)}, {"review_ids": ("missing",)},
            {"evidence_ids": ("missing",)},
        ):
            with self.subTest(changes=changes), self.assertRaises(ReferentialIntegrityError):
                self.repo.append_temporal_graph_snapshot(replace(self.graph, **changes))
            self.assertEqual(self.repo.list_temporal_graph_snapshots(), ())

    def test_assembly_must_be_visible_at_graph_cutoff(self):
        with self.assertRaises(PointInTimeIntegrityError):
            self.repo.append_temporal_graph_snapshot(replace(
                self.graph, information_cutoff=self.assembly.available_to_model_at - timedelta(microseconds=1)
            ))
        self.assertEqual(self.repo.list_temporal_graph_snapshots(), ())

    def test_future_entity_edge_and_review_cannot_enter_a_graph(self):
        entity = self.repo.get_entity_version("temporal-fcf-v1")
        future_entity = replace(
            entity, entity_version_id="future-fcf-version", supersedes_entity_version_id=entity.entity_version_id,
            available_to_model_at=self.graph.generated_at,
        )
        self.repo.append_entity_definition(future_entity)
        edge = next(value for value in self.repo.list_causal_edges() if value.edge_id == "temporal-edge-financial")
        future_edge = replace(edge, edge_id="future-edge", generated_at=self.graph.generated_at)
        self.repo.append_causal_edge(future_edge)
        review = self.repo.get_review(self.graph.review_ids[0])
        future_review = replace(review, review_id="future-edge-review", reviewer_id="another-reviewer",
                                available_to_model_at=self.graph.generated_at)
        self.repo.append_review(future_review)
        for changes in (
            {"entity_version_ids": tuple(future_entity.entity_version_id if value == entity.entity_version_id
                                         else value for value in self.graph.entity_version_ids)},
            {"edge_ids": self.graph.edge_ids + (future_edge.edge_id,)},
            {"review_ids": (future_review.review_id,)},
        ):
            with self.subTest(changes=changes), self.assertRaises(PointInTimeIntegrityError):
                self.repo.append_temporal_graph_snapshot(replace(self.graph, **changes))
            self.assertEqual(self.repo.list_temporal_graph_snapshots(), ())

    def test_graph_preserves_assembly_versions_and_rejects_mixed_ontology(self):
        entity = self.repo.get_entity_version(self.assembly.entity_version_ids[0])
        replacement = replace(entity, entity_version_id="other-tool-version",
                              supersedes_entity_version_id=entity.entity_version_id)
        self.repo.append_entity_definition(replacement)
        repinned = tuple(replacement.entity_version_id if value == entity.entity_version_id else value
                         for value in self.graph.entity_version_ids)
        for changes in ({"entity_version_ids": repinned}, {"ontology_version": "unrelated-ontology"}):
            with self.subTest(changes=changes), self.assertRaises(ReferentialIntegrityError):
                self.repo.append_temporal_graph_snapshot(replace(self.graph, **changes))
        self.assertEqual(self.repo.list_temporal_graph_snapshots(), ())

    def test_graph_edges_and_reviews_must_target_selected_event_and_inputs(self):
        other_event = replace(self.event, event_id="unrelated-event")
        self.repo.append_event(other_event)
        original = next(value for value in self.repo.list_causal_edges()
                        if value.edge_id == "temporal-edge-financial")
        unrelated_edge = replace(original, edge_id="unrelated-edge", event_id=other_event.event_id)
        self.repo.append_causal_edge(unrelated_edge)
        for changes in (
            {"edge_ids": self.graph.edge_ids + (unrelated_edge.edge_id,)},
            {"review_ids": self.assembly.review_ids},
            {"edge_ids": tuple(value for value in self.graph.edge_ids if value != original.edge_id)},
        ):
            with self.subTest(changes=changes), self.assertRaises(ReferentialIntegrityError):
                self.repo.append_temporal_graph_snapshot(replace(self.graph, **changes))
        self.assertEqual(self.repo.list_temporal_graph_snapshots(), ())

    def test_repository_rejects_zero_lag_cycles_and_keeps_strictly_lagged_feedback(self):
        feedback = next(value for value in self.repo.list_causal_edges()
                        if value.edge_id == "temporal-edge-feedback")
        zero_feedback = replace(feedback, edge_id="zero-feedback", lag_min_days=0)
        self.repo.append_causal_edge(zero_feedback)
        cyclic = replace(self.graph, edge_ids=self.graph.edge_ids + (zero_feedback.edge_id,))
        with self.assertRaisesRegex(ValueError, "contemporaneous cycle"):
            self.repo.append_temporal_graph_snapshot(cyclic)
        self.assertEqual(self.repo.list_temporal_graph_snapshots(), ())
        self.assertTrue(self.repo.append_temporal_graph_snapshot(self.graph).inserted)

    def test_explicit_older_versions_remain_valid_after_entity_mention_and_review_revisions(self):
        self.repo.append_temporal_graph_snapshot(self.graph)
        later = self.graph.available_to_model_at + timedelta(days=1)
        entity = self.repo.get_entity_version(self.assembly.entity_version_ids[0])
        disabled = replace(
            entity, entity_version_id="later-disabled-tool", supersedes_entity_version_id=entity.entity_version_id,
            enabled=False, observed_at=later, available_to_model_at=later,
        )
        self.repo.append_entity_definition(disabled)
        mention = self.repo.get_claim_mention(self.assembly.mention_ids[0])
        unresolved = replace(
            mention, mention_id="later-unresolved-mention", supersedes_mention_id=mention.mention_id,
            status=MentionStatus.UNRESOLVED, entity_version_ids=(), information_cutoff=later,
            generated_at=later, available_to_model_at=later,
        )
        self.repo.append_claim_mention(unresolved)
        for review_id in self.assembly.review_ids + self.graph.review_ids:
            review = self.repo.get_review(review_id)
            self.repo.append_review(replace(
                review, review_id=review_id + "-rejected", supersedes_review_id=review_id,
                decision=ReviewDecision.REJECT, information_cutoff=later,
                generated_at=later, available_to_model_at=later,
            ))
        new_assembly = replace(
            self.assembly, assembly_id="later-assembly-with-original-pins", event_id="later-event",
            information_cutoff=later, generated_at=later, available_to_model_at=later,
        )
        new_event = replace(self.event, event_id=new_assembly.event_id, available_to_model_at=later)
        self.assertTrue(self.repo.append_event_assembly(new_event, new_assembly).inserted)
        new_graph = replace(self.graph, snapshot_id="later-graph-with-original-pins", information_cutoff=later,
                            generated_at=later, available_to_model_at=later)
        self.assertTrue(self.repo.append_temporal_graph_snapshot(new_graph).inserted)
        self.assertEqual(self.repo.get_event_assembly(self.assembly.assembly_id), self.assembly)
        self.assertEqual(self.repo.get_temporal_graph_snapshot(self.graph.snapshot_id), self.graph)
        self.assertEqual(self.repo.get_entity_version(entity.entity_version_id), entity)
        self.assertIs(self.repo.get_review(self.graph.review_ids[0]).decision, ReviewDecision.ACCEPT)

    def test_rejected_edge_review_is_retained_without_modifying_its_hypothesis(self):
        original = self.repo.get_review(self.graph.review_ids[0])
        rejected = replace(original, review_id="explicit-edge-rejection", reviewer_id="rejecting-reviewer",
                           decision=ReviewDecision.REJECT)
        self.repo.append_review(rejected)
        edges_before = self.repo.list_causal_edges()
        graph = replace(self.graph, review_ids=(rejected.review_id,))
        self.repo.append_temporal_graph_snapshot(graph)
        self.assertEqual(self.repo.get_temporal_graph_snapshot(graph.snapshot_id).review_ids, (rejected.review_id,))
        self.assertEqual(self.repo.list_causal_edges(), edges_before)

    def test_snapshot_queries_validate_cutoffs_even_for_unknown_records(self):
        for getter, lister in ((self.repo.get_event_assembly, self.repo.list_event_assemblies),
                                (self.repo.get_temporal_graph_snapshot, self.repo.list_temporal_graph_snapshots)):
            self.assertIsNone(getter("missing"))
            for value in ("", " ", 1):
                with self.subTest(getter=getter, value=value), self.assertRaises(ValueError):
                    getter(value)
            for cutoff in (self.graph.information_cutoff.replace(tzinfo=None), "today", 1):
                with self.subTest(getter=getter, cutoff=cutoff), self.assertRaises(ValueError):
                    getter("missing", as_of=cutoff)
                with self.subTest(lister=lister, cutoff=cutoff), self.assertRaises(ValueError):
                    lister(as_of=cutoff)


if __name__ == "__main__":
    unittest.main()
