from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
import tempfile
from threading import Barrier
import unittest

from causal_investment_engine import (
    ClaimMention, EntityDefinition, EntityType, EvidenceSpan, MentionStatus,
    SQLiteResearchRepository,
)
from causal_investment_engine.repository import (
    ImmutableRecordConflict, PointInTimeIntegrityError, ReferentialIntegrityError,
)
from factories import make_evidence, timestamp
from test_claim_repository import CONTENT, make_claim, make_span, seed_claim_evidence


def make_entity(entity_version_id: str = "entity-v1", **changes) -> EntityDefinition:
    values = dict(
        entity_id="synthetic-output", entity_version_id=entity_version_id,
        entity_type=EntityType.ISSUER, canonical_name="Synthetic Output Systems",
        aliases=("OUT", "Output"), ontology_version="synthetic-ontology-v1",
        evidence_ids=("evidence-1",), observed_at=timestamp(1, 13),
        available_to_model_at=timestamp(1, 14), enabled=True,
    )
    values.update(changes)
    return EntityDefinition(**values)


def make_mention(mention_id: str = "mention-1", **changes) -> ClaimMention:
    values = dict(
        mention_id=mention_id, claim_id="claim-1", span=make_span(quote="Output"),
        status=MentionStatus.RESOLVED, entity_version_ids=("entity-v1",),
        basis_evidence_ids=("evidence-1",), information_cutoff=timestamp(1, 16),
        generated_at=timestamp(1, 17), available_to_model_at=timestamp(1, 18),
        method="supplied-synthetic-link", method_version="1",
        ontology_version="synthetic-ontology-v1", data_snapshot_id="synthetic-snapshot-v1",
    )
    values.update(changes)
    return ClaimMention(**values)


def seed_entity_claims(repo: SQLiteResearchRepository) -> None:
    seed_claim_evidence(repo)
    repo.append_claim(make_claim())


class EntityRepositoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = SQLiteResearchRepository()
        self.addCleanup(self.repo.close)
        seed_entity_claims(self.repo)

    def test_round_trip_reopen_and_all_entity_types(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "entities.sqlite3"
            records = tuple(make_entity(
                item.value + "-v1", entity_id=item.value, entity_type=item,
                canonical_name="Synthetic café 🚀\x00 company", aliases=("B", "A", "α"),
            ) for item in EntityType)
            with SQLiteResearchRepository(database) as repo:
                seed_entity_claims(repo)
                for record in records:
                    self.assertTrue(repo.append_entity_definition(record).inserted)
            with SQLiteResearchRepository(database) as repo:
                self.assertEqual(repo.list_entities(), tuple(sorted(records, key=lambda r: r.entity_id)))
                for record in records:
                    self.assertEqual(repo.get_entity(record.entity_id), record)
                    self.assertEqual(repo.get_entity_version(record.entity_version_id), record)
                    self.assertFalse(repo.append_entity_definition(record).inserted)

    def test_basis_requires_canonical_persisted_evidence_visible_at_observation(self) -> None:
        evidence = self.repo.get_evidence("evidence-1")
        self.repo.append_evidence(replace(evidence, evidence_id="duplicate-alias"))
        future = replace(make_evidence("future", family_id="future", available_at=timestamp(2)),
                         first_published_at=timestamp(1))
        self.repo.append_evidence(future)
        for identifier in ("missing", "duplicate-alias"):
            with self.subTest(identifier=identifier), self.assertRaises(ReferentialIntegrityError):
                self.repo.append_entity_definition(make_entity(evidence_ids=(identifier,)))
        with self.assertRaises(PointInTimeIntegrityError):
            self.repo.append_entity_definition(make_entity(
                evidence_ids=("future",), available_to_model_at=timestamp(3),
            ))
        self.assertEqual(self.repo.list_entities(), ())
        self.assertTrue(self.repo.append_entity_definition(make_entity(
            evidence_ids=("future",), observed_at=future.available_to_model_at,
            available_to_model_at=future.available_to_model_at,
        )).inserted)

    def test_entity_visibility_uses_availability_inclusive(self) -> None:
        record = make_entity()
        self.repo.append_entity_definition(record)
        for cutoff in (record.observed_at,
                       record.available_to_model_at - timedelta(microseconds=1)):
            with self.subTest(cutoff=cutoff):
                self.assertIsNone(self.repo.get_entity(record.entity_id, as_of=cutoff))
                self.assertIsNone(self.repo.get_entity_version(record.entity_version_id, as_of=cutoff))
                self.assertEqual(self.repo.list_entities(as_of=cutoff), ())
                self.assertEqual(self.repo.list_entity_versions(as_of=cutoff), ())
        self.assertEqual(self.repo.get_entity(record.entity_id, as_of=record.available_to_model_at), record)

    def test_equal_timestamp_revisions_follow_lineage_and_disabled_tail_has_no_fallback(self) -> None:
        root = make_entity("z-root")
        child = replace(root, entity_version_id="a-child", aliases=("Revised",),
                        supersedes_entity_version_id=root.entity_version_id)
        tail = replace(child, entity_version_id="m-tail", enabled=False,
                       supersedes_entity_version_id=child.entity_version_id)
        for record in (root, child, tail):
            self.repo.append_entity_definition(record)
        self.assertEqual(self.repo.list_entity_versions(root.entity_id), (root, child, tail))
        self.assertEqual(self.repo.get_entity(root.entity_id, as_of=root.available_to_model_at), tail)
        self.assertEqual(self.repo.list_entities(), (tail,))
        self.assertEqual(self.repo.get_entity_version(root.entity_version_id), root)
        self.assertFalse(self.repo.append_entity_definition(root).inserted)

    def test_later_revision_does_not_change_earlier_entity_projection(self) -> None:
        root = make_entity()
        revision = replace(root, entity_version_id="entity-v2", enabled=False,
                           observed_at=timestamp(2), available_to_model_at=timestamp(2, 14),
                           supersedes_entity_version_id=root.entity_version_id)
        self.repo.append_entity_definition(root)
        self.repo.append_entity_definition(revision)
        self.assertEqual(self.repo.get_entity(root.entity_id, as_of=revision.observed_at), root)
        self.assertEqual(self.repo.list_entity_versions(as_of=revision.observed_at), (root,))
        self.assertEqual(self.repo.get_entity(root.entity_id, as_of=revision.available_to_model_at), revision)

    def test_entity_root_fork_missing_parent_identity_and_type_conflicts(self) -> None:
        root = make_entity()
        self.repo.append_entity_definition(root)
        with self.assertRaises(ImmutableRecordConflict):
            self.repo.append_entity_definition(replace(root, entity_version_id="other-root"))
        for changes in (
            {"supersedes_entity_version_id": "missing"},
            {"supersedes_entity_version_id": root.entity_version_id, "entity_id": "other"},
            {"supersedes_entity_version_id": root.entity_version_id, "entity_type": EntityType.SECURITY},
        ):
            with self.subTest(changes=changes), self.assertRaises(ReferentialIntegrityError):
                self.repo.append_entity_definition(replace(root, entity_version_id="child", **changes))
        child = replace(root, entity_version_id="child", supersedes_entity_version_id=root.entity_version_id)
        self.repo.append_entity_definition(child)
        with self.assertRaises(ImmutableRecordConflict):
            self.repo.append_entity_definition(replace(child, entity_version_id="fork"))
        with self.assertRaises(ImmutableRecordConflict):
            self.repo.append_entity_definition(replace(root, canonical_name="Changed name"))

    def test_entity_revisions_reject_reversed_observation_or_availability(self) -> None:
        root = make_entity(observed_at=timestamp(1, 14), available_to_model_at=timestamp(1, 16))
        self.repo.append_entity_definition(root)
        for observed, available in ((timestamp(1, 13), timestamp(1, 17)),
                                     (timestamp(1, 15), timestamp(1, 15))):
            with self.subTest(observed=observed), self.assertRaises(PointInTimeIntegrityError):
                self.repo.append_entity_definition(replace(
                    root, entity_version_id="child", observed_at=observed,
                    available_to_model_at=available, supersedes_entity_version_id=root.entity_version_id,
                ))
        self.assertEqual(self.repo.list_entity_versions(), (root,))

    def test_entity_queries_unknown_filter_order_and_invalid_inputs(self) -> None:
        alpha, zulu = make_entity("a", entity_id="alpha"), make_entity("z", entity_id="zulu")
        self.repo.append_entity_definition(zulu)
        self.repo.append_entity_definition(alpha)
        self.assertEqual(self.repo.list_entities(), (alpha, zulu))
        self.assertEqual(self.repo.list_entity_versions(), (alpha, zulu))
        self.assertEqual(self.repo.list_entity_versions("alpha"), (alpha,))
        self.assertEqual(self.repo.list_entity_versions("missing"), ())
        self.assertIsNone(self.repo.get_entity("missing"))
        self.assertIsNone(self.repo.get_entity_version("missing"))
        for value in ("", " ", 1):
            for operation in (self.repo.get_entity, self.repo.get_entity_version, self.repo.list_entity_versions):
                with self.subTest(value=value, operation=operation), self.assertRaises(ValueError):
                    operation(value)
        for cutoff in ("2026-01-01", timestamp(1).replace(tzinfo=None), 1):
            for operation in (lambda: self.repo.get_entity("missing", as_of=cutoff),
                              lambda: self.repo.get_entity_version("missing", as_of=cutoff),
                              lambda: self.repo.list_entities(as_of=cutoff),
                              lambda: self.repo.list_entity_versions(as_of=cutoff)):
                with self.subTest(cutoff=cutoff), self.assertRaises(ValueError):
                    operation()

    def test_entity_append_preserves_caller_transaction(self) -> None:
        connection = self.repo._connection
        connection.execute("CREATE TABLE caller_records (value TEXT)")
        connection.execute("INSERT INTO caller_records VALUES ('pending')")
        self.repo.append_entity_definition(make_entity())
        with self.assertRaises(ReferentialIntegrityError):
            self.repo.append_entity_definition(make_entity("bad", entity_id="bad", evidence_ids=("missing",)))
        self.assertTrue(connection.in_transaction)
        self.assertEqual(len(self.repo.list_entities()), 1)
        connection.rollback()
        self.assertEqual(self.repo.list_entities(), ())
        self.assertEqual(list(connection.execute("SELECT * FROM caller_records")), [])


class ClaimMentionRepositoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = SQLiteResearchRepository()
        self.addCleanup(self.repo.close)
        seed_entity_claims(self.repo)
        self.repo.append_entity_definition(make_entity())

    def test_resolved_round_trip_reopen_preserves_exact_provenance(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "mentions.sqlite3"
            record = make_mention()
            with SQLiteResearchRepository(database) as repo:
                seed_entity_claims(repo)
                repo.append_entity_definition(make_entity())
                self.assertTrue(repo.append_claim_mention(record).inserted)
            with SQLiteResearchRepository(database) as repo:
                self.assertEqual(repo.get_claim_mention(record.mention_id), record)
                self.assertEqual(repo.list_claim_mentions(), (record,))
                self.assertFalse(repo.append_claim_mention(record).inserted)
                with self.assertRaises(ImmutableRecordConflict):
                    repo.append_claim_mention(replace(record, method_version="2"))

    def test_unresolved_and_ambiguous_states_remain_explicit_without_automatic_resolution(self) -> None:
        second = make_entity("other-v1", entity_id="other", canonical_name="Another Output", aliases=("Output",))
        self.repo.append_entity_definition(second)
        root = make_mention(status=MentionStatus.UNRESOLVED, entity_version_ids=())
        ambiguous = replace(root, mention_id="ambiguous", status=MentionStatus.AMBIGUOUS,
                            entity_version_ids=("other-v1", "entity-v1"),
                            information_cutoff=timestamp(2), generated_at=timestamp(2),
                            available_to_model_at=timestamp(2), supersedes_mention_id=root.mention_id)
        self.repo.append_claim_mentions((root, ambiguous))
        self.assertEqual(self.repo.get_claim_mention(root.mention_id), root)
        self.assertEqual(self.repo.list_claim_mentions(active_only=True), (ambiguous,))
        self.assertEqual(ambiguous.entity_version_ids, ("entity-v1", "other-v1"))

    def test_claim_must_exist_and_be_visible_at_cutoff_not_generation(self) -> None:
        with self.assertRaises(ReferentialIntegrityError):
            self.repo.append_claim_mention(make_mention(claim_id="missing"))
        early = make_mention(information_cutoff=timestamp(1, 14))
        with self.assertRaises(PointInTimeIntegrityError):
            self.repo.append_claim_mention(early)
        self.assertTrue(self.repo.append_claim_mention(replace(
            early, information_cutoff=timestamp(1, 15)
        )).inserted)

    def test_mention_must_be_inside_one_cited_claim_span(self) -> None:
        for span in (make_span(quote="Synthetic"), make_span(quote="10.\x00 Tail")):
            with self.subTest(span=span), self.assertRaises(ReferentialIntegrityError):
                self.repo.append_claim_mention(make_mention(span=span))
        self.repo.append_evidence(make_evidence("uncited", content=CONTENT, family_id="uncited"))
        with self.assertRaises(ReferentialIntegrityError):
            self.repo.append_claim_mention(make_mention(span=make_span("uncited", quote="Output")))
        self.repo.append_claim(make_claim("split", claim_family_id="split", spans=(
            make_span(quote="Output"), make_span(quote="10."),
        )))
        with self.assertRaises(ReferentialIntegrityError):
            self.repo.append_claim_mention(make_mention(claim_id="split", span=make_span()))
        self.assertEqual(self.repo.list_claim_mentions(), ())

    def test_mention_quote_and_offsets_are_verified_exactly(self) -> None:
        span = make_span(quote="Output")
        for bad_span in (replace(span, quote="output"),
                         replace(span, start=span.start + 1, end=span.end + 1)):
            with self.subTest(span=bad_span), self.assertRaises(ReferentialIntegrityError):
                self.repo.append_claim_mention(make_mention(span=bad_span))
        self.assertEqual(self.repo.list_claim_mentions(), ())

    def test_mention_accepts_exact_unicode_and_text_after_nul(self) -> None:
        claim = make_claim("unicode", claim_family_id="unicode", spans=(
            EvidenceSpan("evidence-1", 0, len(CONTENT), CONTENT),
        ))
        self.repo.append_claim(claim)
        for index, quote in enumerate(("café 🚀", "\x00 Tail", "Tail survives.")):
            mention = make_mention(f"unicode-{index}", claim_id=claim.claim_id,
                                    span=make_span(quote=quote), status=MentionStatus.UNRESOLVED,
                                    entity_version_ids=())
            self.repo.append_claim_mention(mention)
            self.assertEqual(self.repo.get_claim_mention(mention.mention_id), mention)

    def test_basis_evidence_requires_canonical_id_and_cutoff_availability(self) -> None:
        original = self.repo.get_evidence("evidence-1")
        self.repo.append_evidence(replace(original, evidence_id="alias"))
        self.repo.append_evidence(replace(make_evidence(
            "future-basis", family_id="future", available_at=timestamp(2)
        ), first_published_at=timestamp(1)))
        for identifier in ("missing", "alias"):
            with self.subTest(identifier=identifier), self.assertRaises(ReferentialIntegrityError):
                self.repo.append_claim_mention(make_mention(basis_evidence_ids=(identifier,)))
        with self.assertRaises(PointInTimeIntegrityError):
            self.repo.append_claim_mention(make_mention(
                basis_evidence_ids=("future-basis",), generated_at=timestamp(3),
                available_to_model_at=timestamp(3),
            ))
        self.assertEqual(self.repo.list_claim_mentions(), ())

    def test_entity_candidates_require_visible_enabled_matching_ontology_versions(self) -> None:
        for record in (
            make_entity("disabled", entity_id="disabled", enabled=False),
            make_entity("different-ontology", entity_id="different", ontology_version="other-v1"),
            make_entity("future-entity", entity_id="future", observed_at=timestamp(1, 13),
                        available_to_model_at=timestamp(2)),
        ):
            self.repo.append_entity_definition(record)
        for identifier in ("missing", "disabled", "different-ontology", "synthetic-output"):
            with self.subTest(identifier=identifier), self.assertRaises(ReferentialIntegrityError):
                self.repo.append_claim_mention(make_mention(entity_version_ids=(identifier,)))
        with self.assertRaises(PointInTimeIntegrityError):
            self.repo.append_claim_mention(make_mention(
                entity_version_ids=("future-entity",), generated_at=timestamp(3),
                available_to_model_at=timestamp(3),
            ))
        self.assertEqual(self.repo.list_claim_mentions(), ())

    def test_ambiguous_candidates_cannot_be_two_versions_of_one_identity(self) -> None:
        self.repo.append_entity_definition(make_entity(
            "entity-v2", supersedes_entity_version_id="entity-v1",
        ))
        with self.assertRaises(ReferentialIntegrityError):
            self.repo.append_claim_mention(make_mention(
                status=MentionStatus.AMBIGUOUS, entity_version_ids=("entity-v1", "entity-v2"),
            ))

    def test_pinned_older_enabled_version_is_allowed_after_disabled_revision(self) -> None:
        self.repo.append_entity_definition(make_entity(
            "entity-disabled", enabled=False, supersedes_entity_version_id="entity-v1",
        ))
        self.assertFalse(self.repo.get_entity("synthetic-output").enabled)
        mention = make_mention(entity_version_ids=("entity-v1",))
        self.repo.append_claim_mention(mention)
        self.assertEqual(self.repo.get_claim_mention(mention.mention_id), mention)

    def test_mention_ontology_can_differ_from_original_claim_when_entity_version_matches(self) -> None:
        self.repo.append_entity_definition(make_entity(
            "entity-ontology-v2", ontology_version="ontology-v2",
            supersedes_entity_version_id="entity-v1",
        ))
        mention = make_mention(entity_version_ids=("entity-ontology-v2",), ontology_version="ontology-v2")
        self.repo.append_claim_mention(mention)
        self.assertEqual(self.repo.get_claim_mention(mention.mention_id), mention)

    def test_supersession_preserves_history_and_active_projection_until_new_availability(self) -> None:
        root = make_mention(status=MentionStatus.UNRESOLVED, entity_version_ids=())
        resolved = make_mention("resolved", information_cutoff=timestamp(2),
                                generated_at=timestamp(2, 13), available_to_model_at=timestamp(2, 14),
                                supersedes_mention_id=root.mention_id)
        self.repo.append_claim_mentions((root, resolved))
        self.assertEqual(self.repo.list_claim_mentions(), (root, resolved))
        for cutoff in (resolved.information_cutoff, resolved.generated_at,
                       resolved.available_to_model_at - timedelta(microseconds=1)):
            with self.subTest(cutoff=cutoff):
                self.assertEqual(self.repo.list_claim_mentions(as_of=cutoff, active_only=True), (root,))
                self.assertIsNone(self.repo.get_claim_mention(resolved.mention_id, as_of=cutoff))
        self.assertEqual(self.repo.list_claim_mentions(
            as_of=resolved.available_to_model_at, active_only=True
        ), (resolved,))
        self.assertEqual(self.repo.get_claim_mention(root.mention_id), root)
        self.assertFalse(self.repo.append_claim_mention(root).inserted)

    def test_equal_timestamp_mention_tail_uses_lineage_not_lexical_id(self) -> None:
        root = make_mention("z-root", information_cutoff=timestamp(1, 18),
                            generated_at=timestamp(1, 18), available_to_model_at=timestamp(1, 18))
        child = replace(root, mention_id="a-child", supersedes_mention_id=root.mention_id,
                        status=MentionStatus.UNRESOLVED, entity_version_ids=())
        self.repo.append_claim_mentions((root, child))
        self.assertEqual(self.repo.list_claim_mentions(active_only=True, as_of=root.available_to_model_at),
                         (child,))

    def test_mention_root_and_linear_successor_conflicts(self) -> None:
        root = make_mention()
        self.repo.append_claim_mention(root)
        with self.assertRaises(ImmutableRecordConflict):
            self.repo.append_claim_mention(replace(root, mention_id="other-root"))
        child = make_mention("child", information_cutoff=timestamp(2), generated_at=timestamp(2),
                             available_to_model_at=timestamp(2), supersedes_mention_id=root.mention_id)
        self.repo.append_claim_mention(child)
        with self.assertRaises(ImmutableRecordConflict):
            self.repo.append_claim_mention(replace(child, mention_id="fork"))
        self.assertEqual(self.repo.list_claim_mentions(), (root, child))

    def test_parent_mention_must_exist_and_match_claim_and_span_at_cutoff(self) -> None:
        root = make_mention()
        self.repo.append_claim_mention(root)
        child = make_mention("child", information_cutoff=timestamp(2), generated_at=timestamp(2),
                             available_to_model_at=timestamp(2), supersedes_mention_id=root.mention_id)
        self.repo.append_claim(make_claim("other-claim", claim_family_id="other"))
        for changes in ({"supersedes_mention_id": "missing"}, {"claim_id": "other-claim"},
                        {"span": make_span(quote="10.")}):
            with self.subTest(changes=changes), self.assertRaises(ReferentialIntegrityError):
                self.repo.append_claim_mention(replace(child, **changes))
        with self.assertRaises(PointInTimeIntegrityError):
            self.repo.append_claim_mention(replace(child, information_cutoff=timestamp(1, 17)))
        self.assertEqual(self.repo.list_claim_mentions(), (root,))

    def test_distinct_scopes_can_have_roots_and_queries_filter_by_claim(self) -> None:
        root = make_mention()
        number = make_mention("number", span=make_span(quote="10."), status=MentionStatus.UNRESOLVED,
                              entity_version_ids=())
        self.repo.append_claim(make_claim("other-claim", claim_family_id="other"))
        other = make_mention("other", claim_id="other-claim")
        self.repo.append_claim_mentions((root, number, other))
        self.assertEqual(self.repo.list_claim_mentions(claim_id="other-claim"), (other,))
        self.assertEqual(self.repo.list_claim_mentions(claim_id="claim-1", active_only=True), (root, number))
        self.assertIsNone(self.repo.get_claim_mention("missing"))
        self.assertEqual(self.repo.list_claim_mentions(claim_id="missing"), ())

    def test_atomic_batches_reject_duplicate_ids_invalid_shapes_and_late_failure(self) -> None:
        root = make_mention()
        for values in ((), [root], (root, root), (root, object()), "mentions"):
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.repo.append_claim_mentions(values)
        with self.assertRaises(ValueError):
            self.repo.append_claim_mention(object())
        with self.assertRaises(ReferentialIntegrityError):
            self.repo.append_claim_mentions((root, make_mention("bad", claim_id="missing")))
        self.assertEqual(self.repo.list_claim_mentions(), ())

    def test_batch_parent_order_and_existing_retries_are_transactional(self) -> None:
        root = make_mention()
        child = make_mention("child", information_cutoff=timestamp(2), generated_at=timestamp(2),
                             available_to_model_at=timestamp(2), supersedes_mention_id=root.mention_id)
        with self.assertRaises(ReferentialIntegrityError):
            self.repo.append_claim_mentions((child, root))
        self.assertEqual(self.repo.list_claim_mentions(), ())
        self.repo.append_claim_mention(root)
        self.assertEqual(tuple(result.inserted for result in self.repo.append_claim_mentions((root, child))),
                         (False, True))
        with self.assertRaises(ImmutableRecordConflict):
            self.repo.append_claim_mentions((
                make_mention("another", span=make_span(quote="10.")),
                replace(root, method_version="different"),
            ))
        self.assertEqual(self.repo.list_claim_mentions(), (root, child))

    def test_mention_writes_preserve_caller_transaction_on_success_and_failure(self) -> None:
        connection = self.repo._connection
        connection.execute("CREATE TABLE caller_records (value TEXT)")
        connection.execute("INSERT INTO caller_records VALUES ('pending')")
        self.repo.append_claim_mention(make_mention())
        with self.assertRaises(ReferentialIntegrityError):
            self.repo.append_claim_mentions((
                make_mention("second", span=make_span(quote="10.")),
                make_mention("bad", claim_id="missing"),
            ))
        self.assertTrue(connection.in_transaction)
        self.assertEqual(len(self.repo.list_claim_mentions()), 1)
        connection.rollback()
        self.assertEqual(self.repo.list_claim_mentions(), ())
        self.assertEqual(list(connection.execute("SELECT * FROM caller_records")), [])

    def test_mention_queries_reject_invalid_identifiers_times_and_flags(self) -> None:
        for identifier in ("", " ", 1):
            with self.subTest(identifier=identifier), self.assertRaises(ValueError):
                self.repo.get_claim_mention(identifier)
            with self.subTest(claim=identifier), self.assertRaises(ValueError):
                self.repo.list_claim_mentions(claim_id=identifier)
        for cutoff in ("2026-01-01", timestamp(1).replace(tzinfo=None), 1):
            with self.subTest(cutoff=cutoff), self.assertRaises(ValueError):
                self.repo.get_claim_mention("missing", as_of=cutoff)
            with self.subTest(list_cutoff=cutoff), self.assertRaises(ValueError):
                self.repo.list_claim_mentions(as_of=cutoff)
        for active in (1, "yes", None):
            with self.subTest(active=active), self.assertRaises(ValueError):
                self.repo.list_claim_mentions(active_only=active)


class EntityMentionConcurrencyTests(unittest.TestCase):
    def test_concurrent_entity_retries_and_competing_revisions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "entities.sqlite3"
            with SQLiteResearchRepository(database) as repo:
                seed_entity_claims(repo)
            barrier = Barrier(2)

            def append_root(_):
                with SQLiteResearchRepository(database) as repo:
                    barrier.wait(timeout=10)
                    return repo.append_entity_definition(make_entity()).inserted

            with ThreadPoolExecutor(max_workers=2) as executor:
                self.assertEqual(sorted(executor.map(append_root, range(2))), [False, True])

            def append_revision(index):
                with SQLiteResearchRepository(database) as repo:
                    barrier.wait(timeout=10)
                    try:
                        return repo.append_entity_definition(make_entity(
                            f"revision-{index}", supersedes_entity_version_id="entity-v1"
                        )).inserted
                    except ImmutableRecordConflict:
                        return False

            with ThreadPoolExecutor(max_workers=2) as executor:
                self.assertEqual(sorted(executor.map(append_revision, range(2))), [False, True])
            with SQLiteResearchRepository(database) as repo:
                self.assertEqual(len(repo.list_entity_versions()), 2)

    def test_concurrent_mention_retries_and_competing_revisions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "mentions.sqlite3"
            with SQLiteResearchRepository(database) as repo:
                seed_entity_claims(repo)
                repo.append_entity_definition(make_entity())
            barrier = Barrier(2)

            def append_root(_):
                with SQLiteResearchRepository(database) as repo:
                    barrier.wait(timeout=10)
                    return repo.append_claim_mention(make_mention()).inserted

            with ThreadPoolExecutor(max_workers=2) as executor:
                self.assertEqual(sorted(executor.map(append_root, range(2))), [False, True])

            def append_revision(index):
                with SQLiteResearchRepository(database) as repo:
                    barrier.wait(timeout=10)
                    try:
                        return repo.append_claim_mention(make_mention(
                            f"revision-{index}", supersedes_mention_id="mention-1",
                            information_cutoff=timestamp(2), generated_at=timestamp(2),
                            available_to_model_at=timestamp(2),
                        )).inserted
                    except ImmutableRecordConflict:
                        return False

            with ThreadPoolExecutor(max_workers=2) as executor:
                self.assertEqual(sorted(executor.map(append_revision, range(2))), [False, True])
            with SQLiteResearchRepository(database) as repo:
                self.assertEqual(len(repo.list_claim_mentions()), 2)
                self.assertEqual(len(repo.list_claim_mentions(active_only=True)), 1)


if __name__ == "__main__":
    unittest.main()
