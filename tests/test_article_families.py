from __future__ import annotations

from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

from causal_investment_engine import (
    ArticleFamily,
    ArticleFamilyService,
    ArticleRelationship,
    ArticleRelationshipRetraction,
    ArticleRelationType,
    EvidenceRecord,
    EvidenceStatus,
    IngestionEnvelope,
    IngestionService,
    LicenseClass,
    LineageRelation,
    SourceDefinition,
    SourceTier,
    SourceType,
    SourceUse,
)
from causal_investment_engine.repository import (
    AppendResult,
    ImmutableRecordConflict,
    PointInTimeIntegrityError,
    ReferentialIntegrityError,
    SQLiteResearchRepository,
)
from causal_investment_engine.repository.serialization import immutable_record_hash

from factories import make_evidence, timestamp


def make_relationship(
    relationship_id: str = "relationship-a-b",
    evidence_id: str = "article-a",
    related_evidence_id: str = "article-b",
    *,
    observed_at: datetime | None = None,
    available_at: datetime | None = None,
    relation_type: ArticleRelationType = ArticleRelationType.EXACT_COPY,
    basis_evidence_id: str | None = None,
) -> ArticleRelationship:
    return ArticleRelationship(
        relationship_id=relationship_id,
        evidence_id=evidence_id,
        related_evidence_id=related_evidence_id,
        relation_type=relation_type,
        observed_at=observed_at or timestamp(2),
        available_to_model_at=available_at or timestamp(3),
        method="synthetic-exact-comparison",
        method_version="fixture-1",
        basis_evidence_id=basis_evidence_id,
    )


def make_retraction(
    *,
    retraction_id: str = "retraction-a-b",
    relationship_id: str = "relationship-a-b",
    observed_at: datetime | None = None,
    available_at: datetime | None = None,
    basis_evidence_id: str = "basis",
) -> ArticleRelationshipRetraction:
    return ArticleRelationshipRetraction(
        retraction_id=retraction_id,
        relationship_id=relationship_id,
        observed_at=observed_at or timestamp(5),
        available_to_model_at=available_at or timestamp(6),
        reason="Synthetic review withdrew the relationship assertion.",
        method="synthetic-human-review",
        method_version="fixture-1",
        basis_evidence_id=basis_evidence_id,
    )


class ArticleFamilyContractTests(unittest.TestCase):
    def test_relationships_retractions_and_families_are_immutable(self) -> None:
        records = (
            make_relationship(),
            make_retraction(),
            ArticleFamily(
                as_of=timestamp(3),
                evidence_ids=("article-a", "article-b"),
                relationship_ids=("relationship-a-b",),
            ),
        )
        for record, field in zip(
            records, ("method", "reason", "evidence_ids"), strict=True
        ):
            with self.subTest(record=type(record).__name__):
                with self.assertRaises(FrozenInstanceError):
                    setattr(record, field, "changed")

    def test_exact_copy_is_canonical_but_syndication_preserves_direction(self) -> None:
        forward = make_relationship()
        backward = make_relationship(
            evidence_id="article-b", related_evidence_id="article-a"
        )
        self.assertEqual(forward, backward)
        self.assertEqual(immutable_record_hash(forward), immutable_record_hash(backward))
        declared = make_relationship(
            evidence_id="article-b",
            related_evidence_id="article-a",
            relation_type=ArticleRelationType.DECLARED_SYNDICATION,
            basis_evidence_id="basis",
        )
        self.assertEqual(declared.evidence_id, "article-b")
        self.assertEqual(declared.related_evidence_id, "article-a")
        self.assertNotEqual(
            declared,
            replace(declared, evidence_id="article-a", related_evidence_id="article-b"),
        )

    def test_relationship_validation_rejects_missing_and_untyped_fields(self) -> None:
        record = make_relationship()
        for field in (
            "relationship_id", "evidence_id", "related_evidence_id", "method",
            "method_version",
        ):
            for value in (None, "", " \n", 17, b"bytes", "bad\ud800"):
                with self.subTest(field=field, value=repr(value)):
                    with self.assertRaises((ValueError, TypeError)):
                        replace(record, **{field: value})
        for value in ("exact_copy", "declared_syndication", None, 1):
            with self.subTest(relation_type=value):
                with self.assertRaises((ValueError, TypeError)):
                    replace(record, relation_type=value)
        with self.assertRaises((ValueError, TypeError)):
            replace(record, related_evidence_id=record.evidence_id)
        with self.assertRaises((ValueError, TypeError)):
            replace(record, relation_type=ArticleRelationType.DECLARED_SYNDICATION)
        for value in ("", "  ", 1, b"basis", "bad\ud800"):
            with self.subTest(basis=repr(value)):
                with self.assertRaises((ValueError, TypeError)):
                    replace(record, basis_evidence_id=value)

    def test_retraction_requires_all_identifiers_reason_and_provenance(self) -> None:
        record = make_retraction()
        for field in (
            "retraction_id", "relationship_id", "reason", "method",
            "method_version", "basis_evidence_id",
        ):
            for value in (None, "", " \n", 1, b"bytes", "bad\ud800"):
                with self.subTest(field=field, value=repr(value)):
                    with self.assertRaises((ValueError, TypeError)):
                        replace(record, **{field: value})

    def test_time_contracts_reject_naive_invalid_and_reversed_instants(self) -> None:
        for record in (make_relationship(), make_retraction()):
            for field in ("observed_at", "available_to_model_at"):
                for value in (None, timestamp(2).replace(tzinfo=None), "2026-01-02", 1):
                    with self.subTest(record=type(record).__name__, field=field, value=value):
                        with self.assertRaises((ValueError, TypeError)):
                            replace(record, **{field: value})
            with self.assertRaises((ValueError, TypeError)):
                replace(
                    record,
                    available_to_model_at=record.observed_at - timedelta(microseconds=1),
                )

    def test_fold_times_normalize_before_ordering(self) -> None:
        zone = ZoneInfo("America/New_York")
        observed = datetime(2026, 11, 1, 1, 45, tzinfo=zone, fold=0)
        available = datetime(2026, 11, 1, 1, 15, tzinfo=zone, fold=1)
        for record in (make_relationship(), make_retraction()):
            with self.subTest(record=type(record).__name__):
                normalized = replace(
                    record, observed_at=observed, available_to_model_at=available
                )
                self.assertIs(normalized.observed_at.tzinfo, timezone.utc)
                self.assertIs(normalized.available_to_model_at.tzinfo, timezone.utc)
                self.assertEqual(normalized.observed_at, observed.astimezone(timezone.utc))
                self.assertEqual(
                    normalized.available_to_model_at, available.astimezone(timezone.utc)
                )
                with self.assertRaises((ValueError, TypeError)):
                    replace(record, observed_at=available, available_to_model_at=observed)

    def test_family_ids_are_canonical_and_timestamp_is_explicit(self) -> None:
        family = ArticleFamily(
            as_of=timestamp(3).astimezone(timezone(timedelta(hours=3))),
            evidence_ids=("article-b", "article-a"),
            relationship_ids=("relationship-z", "relationship-a"),
        )
        self.assertEqual(family.evidence_ids, ("article-a", "article-b"))
        self.assertEqual(family.relationship_ids, ("relationship-a", "relationship-z"))
        self.assertIs(family.as_of.tzinfo, timezone.utc)
        for field, value in (
            ("evidence_ids", []),
            ("evidence_ids", ()),
            ("evidence_ids", ("article-a", "article-a")),
            ("evidence_ids", ("",)),
            ("relationship_ids", ["relationship-a"]),
            ("relationship_ids", ("relationship-a", "relationship-a")),
            ("relationship_ids", (1,)),
            ("as_of", None),
            ("as_of", timestamp(3).replace(tzinfo=None)),
        ):
            with self.subTest(field=field, value=value):
                with self.assertRaises((ValueError, TypeError)):
                    replace(family, **{field: value})


class ArticleFamilyRepositoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "article-families.sqlite3"
        self.repo = SQLiteResearchRepository(self.db_path)
        for evidence_id in ("article-a", "article-b", "article-c"):
            self.repo.append_evidence(
                make_evidence(
                    evidence_id,
                    family_id=f"synthetic-family-{evidence_id}",
                    content="Synthetic shared article.\r\n半導体 e\u0301",
                )
            )
        self.repo.append_evidence(
            make_evidence("basis", family_id="synthetic-basis", content="Synthetic attribution.")
        )

    def tearDown(self) -> None:
        self.repo.close()
        self.temp_dir.cleanup()

    def memberships(self, day: int, **kwargs: object) -> set[tuple[str, ...]]:
        return {
            family.evidence_ids
            for family in self.repo.list_article_families(as_of=timestamp(day), **kwargs)
        }

    def test_relationship_round_trip_idempotency_and_reopen(self) -> None:
        relationship = make_relationship()
        self.assertEqual(
            self.repo.append_article_relationship(relationship),
            AppendResult(relationship.relationship_id, inserted=True),
        )
        self.repo.close()
        self.repo = SQLiteResearchRepository(self.db_path)
        restored = self.repo.get_article_relationship(relationship.relationship_id)
        self.assertEqual(restored, relationship)
        self.assertEqual(immutable_record_hash(restored), immutable_record_hash(relationship))
        self.assertEqual(
            self.repo.append_article_relationship(relationship),
            AppendResult(relationship.relationship_id, inserted=False),
        )
        self.assertEqual(
            self.repo.append_article_relationship(
                replace(relationship, evidence_id="article-b", related_evidence_id="article-a")
            ),
            AppendResult(relationship.relationship_id, inserted=False),
        )
        self.assertEqual(self.repo.list_article_relationships(), (relationship,))

    def test_changed_relationship_payload_conflicts_without_mutating_history(self) -> None:
        relationship = make_relationship()
        self.repo.append_article_relationship(relationship)
        for changes in (
            {"method": "different-review"},
            {"method_version": "fixture-2"},
            {"observed_at": timestamp(1)},
            {"available_to_model_at": timestamp(4)},
            {"related_evidence_id": "article-c"},
            {"basis_evidence_id": "basis"},
        ):
            with self.subTest(changes=changes):
                with self.assertRaises(ImmutableRecordConflict):
                    self.repo.append_article_relationship(replace(relationship, **changes))
                self.assertEqual(
                    self.repo.get_article_relationship(relationship.relationship_id), relationship
                )

    def test_visibility_uses_model_availability_inclusively(self) -> None:
        relationship = make_relationship(observed_at=timestamp(1), available_at=timestamp(3))
        self.repo.append_article_relationship(relationship)
        just_before = timestamp(3) - timedelta(microseconds=1)
        self.assertIsNone(
            self.repo.get_article_relationship(relationship.relationship_id, as_of=just_before)
        )
        self.assertEqual(self.repo.list_article_relationships(as_of=just_before), ())
        self.assertEqual(
            self.repo.get_article_relationship(relationship.relationship_id, as_of=timestamp(3)),
            relationship,
        )
        self.assertEqual(self.repo.list_article_relationships(as_of=timestamp(3)), (relationship,))
        self.assertIn(("article-a",), self.memberships(2))
        self.assertIn(("article-a", "article-b"), self.memberships(3))

    def test_endpoints_and_basis_must_exist_and_be_visible_when_observed(self) -> None:
        self.repo.append_evidence(
            make_evidence("future", available_at=timestamp(4), family_id="future-family")
        )
        base = make_relationship(
            relation_type=ArticleRelationType.DECLARED_SYNDICATION,
            basis_evidence_id="basis",
            available_at=timestamp(5),
        )
        for field in ("evidence_id", "related_evidence_id", "basis_evidence_id"):
            for value, error in (
                ("unknown", ReferentialIntegrityError),
                ("future", PointInTimeIntegrityError),
            ):
                with self.subTest(field=field, value=value):
                    with self.assertRaises(error):
                        self.repo.append_article_relationship(replace(base, **{field: value}))
        self.assertEqual(self.repo.list_article_relationships(), ())

    def test_exact_copy_requires_identical_content(self) -> None:
        for evidence_id, content in (
            ("different", "Synthetic independent reporting about the same event."),
            ("newline-change", "Synthetic shared article.\n半導体 e\u0301"),
            ("unicode-change", "Synthetic shared article.\r\n半導体 é"),
        ):
            self.repo.append_evidence(
                make_evidence(evidence_id, family_id=evidence_id, content=content)
            )
            with self.subTest(evidence_id=evidence_id):
                with self.assertRaises(ValueError):
                    self.repo.append_article_relationship(
                        make_relationship(related_evidence_id=evidence_id)
                    )
        self.assertEqual(self.repo.list_article_relationships(), ())

    def test_declared_syndication_accepts_changed_text_and_preserves_attribution(self) -> None:
        child = make_evidence(
            "syndicated-child",
            family_id="synthetic-republication",
            content="Synthetic shortened republication with explicit attribution.",
        )
        self.repo.append_evidence(child)
        relationship = make_relationship(
            "declared-child-to-origin",
            child.evidence_id,
            "article-a",
            relation_type=ArticleRelationType.DECLARED_SYNDICATION,
            basis_evidence_id="basis",
        )
        self.repo.append_article_relationship(relationship)
        self.assertEqual(self.repo.get_article_relationship(relationship.relationship_id), relationship)
        self.assertIn(("article-a", "syndicated-child"), self.memberships(3))
        self.assertIn(
            ("article-a",), self.memberships(3, relation_type=ArticleRelationType.EXACT_COPY)
        )
        self.assertEqual(
            self.repo.list_article_relationships(relation_type=ArticleRelationType.DECLARED_SYNDICATION),
            (relationship,),
        )
        self.assertEqual(
            self.repo.list_article_relationships(relation_type=ArticleRelationType.EXACT_COPY), ()
        )
        # Attribution evidence is an audit reference, not a graph member by implication.
        self.assertIn(("basis",), self.memberships(3))

    def test_late_bridge_changes_only_later_family_snapshots(self) -> None:
        first = make_relationship()
        bridge = make_relationship(
            "bridge-b-c", "article-b", "article-c",
            observed_at=timestamp(4), available_at=timestamp(5),
        )
        self.repo.append_article_relationship(first)
        earlier = self.repo.list_article_families(as_of=timestamp(3))
        self.repo.append_article_relationship(bridge)
        self.assertEqual(self.repo.list_article_families(as_of=timestamp(3)), earlier)
        self.assertIn(("article-a", "article-b"), self.memberships(4))
        self.assertIn(("article-c",), self.memberships(4))
        self.assertIn(("article-a", "article-b", "article-c"), self.memberships(5))
        combined = next(
            f for f in self.repo.list_article_families(as_of=timestamp(5))
            if len(f.evidence_ids) == 3
        )
        self.assertEqual(combined.relationship_ids, ("bridge-b-c", "relationship-a-b"))
        self.assertEqual(combined.as_of, timestamp(5))

    def test_unavailable_evidence_is_excluded_even_as_a_singleton(self) -> None:
        self.repo.append_evidence(
            make_evidence("later-article", available_at=timestamp(5), family_id="later")
        )
        self.assertNotIn(("later-article",), self.memberships(4))
        self.assertIn(("later-article",), self.memberships(5))
        self.assertEqual(self.repo.list_article_families(as_of=timestamp(1, 0)), ())

    def test_document_families_and_evidence_lineage_are_not_implicit_edges(self) -> None:
        parent = self.repo.get_evidence("article-a")
        self.assertIsNotNone(parent)
        for evidence_id, relation in (
            ("article-correction", LineageRelation.CORRECTION),
            ("legacy-syndication", LineageRelation.SYNDICATION),
        ):
            self.repo.append_evidence(
                make_evidence(
                    evidence_id,
                    family_id=parent.document_family_id,
                    parent_evidence_id=parent.evidence_id,
                    relation=relation,
                    available_at=timestamp(2),
                )
            )
        families = self.repo.list_article_families(as_of=timestamp(3))
        self.assertTrue(all(len(f.evidence_ids) == 1 for f in families))
        self.assertTrue(all(f.relationship_ids == () for f in families))

    def test_retraction_splits_future_family_but_preserves_audit_history(self) -> None:
        relationship = make_relationship()
        self.repo.append_article_relationship(relationship)
        before = self.repo.list_article_families(as_of=timestamp(4))
        retraction = make_retraction()
        self.assertEqual(
            self.repo.append_article_relationship_retraction(retraction),
            AppendResult(retraction.retraction_id, inserted=True),
        )
        self.assertEqual(self.repo.list_article_families(as_of=timestamp(4)), before)
        self.assertIn(("article-a", "article-b"), self.memberships(5))
        self.assertIn(("article-a",), self.memberships(6))
        self.assertIn(("article-b",), self.memberships(6))
        self.assertEqual(self.repo.get_article_relationship(relationship.relationship_id), relationship)
        self.assertEqual(self.repo.list_article_relationships(), (relationship,))
        self.assertEqual(self.repo.list_article_relationships(active_only=True), ())
        self.assertEqual(
            self.repo.list_article_relationships(as_of=timestamp(5), active_only=True), (relationship,)
        )
        self.assertEqual(self.repo.list_article_relationship_retractions(as_of=timestamp(5)), ())
        self.assertEqual(
            self.repo.list_article_relationship_retractions(as_of=timestamp(6)), (retraction,)
        )
        self.assertEqual(
            self.repo.list_article_relationship_retractions(relationship_id=relationship.relationship_id),
            (retraction,),
        )

    def test_retraction_retries_reopen_and_conflicts(self) -> None:
        self.repo.append_article_relationship(make_relationship())
        retraction = make_retraction()
        self.repo.append_article_relationship_retraction(retraction)
        self.repo.close()
        self.repo = SQLiteResearchRepository(self.db_path)
        self.assertEqual(self.repo.list_article_relationship_retractions(), (retraction,))
        self.assertEqual(
            self.repo.append_article_relationship_retraction(retraction),
            AppendResult(retraction.retraction_id, inserted=False),
        )
        self.assertFalse(self.repo.append_article_relationship(make_relationship()).inserted)
        for changes in (
            {"reason": "Changed reason"},
            {"method_version": "fixture-2"},
            {"retraction_id": "second-retraction"},
        ):
            with self.subTest(changes=changes):
                with self.assertRaises(ImmutableRecordConflict):
                    self.repo.append_article_relationship_retraction(replace(retraction, **changes))
        self.assertEqual(self.repo.list_article_relationship_retractions(), (retraction,))

    def test_retraction_requires_visible_relation_and_basis(self) -> None:
        self.repo.append_article_relationship(make_relationship())
        self.repo.append_evidence(
            make_evidence("future-basis", available_at=timestamp(7), family_id="future-basis")
        )
        for changes, error in (
            ({"relationship_id": "unknown"}, ReferentialIntegrityError),
            ({"basis_evidence_id": "unknown"}, ReferentialIntegrityError),
            ({"basis_evidence_id": "future-basis"}, PointInTimeIntegrityError),
            ({"observed_at": timestamp(2)}, PointInTimeIntegrityError),
        ):
            with self.subTest(changes=changes):
                with self.assertRaises(error):
                    self.repo.append_article_relationship_retraction(replace(make_retraction(), **changes))
        self.assertEqual(self.repo.list_article_relationship_retractions(), ())

    def test_retiring_one_of_multiple_connections_keeps_supported_membership(self) -> None:
        first = make_relationship()
        other = make_relationship(
            "separate-attribution", "article-b", "article-a",
            relation_type=ArticleRelationType.DECLARED_SYNDICATION,
            basis_evidence_id="basis",
        )
        self.repo.append_article_relationships((first, other))
        self.repo.append_article_relationship_retraction(make_retraction())
        self.assertIn(("article-a", "article-b"), self.memberships(6))
        self.assertIn(("article-a",), self.memberships(6, relation_type=ArticleRelationType.EXACT_COPY))
        family = next(
            f for f in self.repo.list_article_families(as_of=timestamp(6)) if len(f.evidence_ids) == 2
        )
        self.assertEqual(family.relationship_ids, (other.relationship_id,))

    def test_batch_append_rolls_back_prior_insert_on_reference_or_id_failure(self) -> None:
        first = make_relationship()
        failures = (
            (make_relationship("missing", related_evidence_id="missing"), ReferentialIntegrityError),
            (replace(first, method_version="conflicting"), ImmutableRecordConflict),
        )
        for bad, error in failures:
            with self.subTest(error=error.__name__):
                with self.assertRaises(error):
                    self.repo.append_article_relationships((first, bad))
                self.assertEqual(self.repo.list_article_relationships(), ())
        self.assertEqual(self.repo.append_article_relationships(()), ())
        self.assertEqual(
            self.repo.append_article_relationships((first, first)),
            (AppendResult(first.relationship_id, True), AppendResult(first.relationship_id, False)),
        )

    def test_batch_savepoint_preserves_caller_work_and_does_not_commit_it(self) -> None:
        self.repo._connection.execute("BEGIN")
        pending = make_evidence("pending", family_id="pending")
        self.repo.append_evidence(pending)
        with self.assertRaises(ReferentialIntegrityError):
            self.repo.append_article_relationships(
                (make_relationship(), make_relationship("missing", related_evidence_id="missing"))
            )
        self.assertTrue(self.repo._connection.in_transaction)
        self.assertEqual(self.repo.get_evidence(pending.evidence_id), pending)
        self.assertEqual(self.repo.list_article_relationships(), ())
        self.repo.append_article_relationship(make_relationship())
        with SQLiteResearchRepository(self.db_path) as reader:
            self.assertIsNone(reader.get_evidence(pending.evidence_id))
            self.assertEqual(reader.list_article_relationships(), ())
        self.repo._connection.rollback()
        self.assertIsNone(self.repo.get_evidence(pending.evidence_id))
        self.assertEqual(self.repo.list_article_relationships(), ())

    def test_empty_queries_and_invalid_query_inputs(self) -> None:
        self.assertIsNone(self.repo.get_article_relationship("unknown"))
        self.assertEqual(self.repo.list_article_relationship_retractions(relationship_id="unknown"), ())
        for value in (None, "", 1, b"id"):
            with self.subTest(id=value):
                with self.assertRaises((ValueError, TypeError)):
                    self.repo.get_article_relationship(value)
        for cutoff in ("2026-01-02", 1, timestamp(2).replace(tzinfo=None)):
            for query in (
                lambda: self.repo.get_article_relationship("unknown", as_of=cutoff),
                lambda: self.repo.list_article_relationships(as_of=cutoff),
                lambda: self.repo.list_article_relationship_retractions(as_of=cutoff),
                lambda: self.repo.list_article_families(as_of=cutoff),
            ):
                with self.subTest(cutoff=cutoff, query=query):
                    with self.assertRaises((ValueError, TypeError)):
                        query()
        for query in (
            lambda: self.repo.list_article_families(),
            lambda: self.repo.list_article_families(as_of=None),
            lambda: self.repo.list_article_relationships(relation_type="exact_copy"),
            lambda: self.repo.list_article_families(as_of=timestamp(3), relation_type="exact_copy"),
            lambda: self.repo.list_article_relationships(active_only=1),
        ):
            with self.subTest(query=query):
                with self.assertRaises((ValueError, TypeError)):
                    query()

    def test_repository_visibility_and_retry_use_absolute_fold_instants(self) -> None:
        zone = ZoneInfo("America/New_York")
        earlier = datetime(2026, 11, 1, 1, 30, tzinfo=zone, fold=0)
        later = datetime(2026, 11, 1, 1, 30, tzinfo=zone, fold=1)
        relationship = make_relationship(observed_at=earlier, available_at=later)
        self.repo.append_article_relationship(relationship)
        self.assertIsNone(self.repo.get_article_relationship(relationship.relationship_id, as_of=earlier))
        self.assertEqual(self.repo.get_article_relationship(relationship.relationship_id, as_of=later), relationship)
        self.assertFalse(
            self.repo.append_article_relationship(
                replace(
                    relationship,
                    observed_at=earlier.astimezone(timezone.utc),
                    available_to_model_at=later.astimezone(timezone.utc),
                )
            ).inserted
        )

    def test_family_query_uses_one_snapshot_when_a_writer_adds_a_node_and_bridge(self) -> None:
        self.repo.append_article_relationship(make_relationship())
        before = self.repo.list_article_families(as_of=timestamp(3))
        existing_query = self.repo.list_article_relationships
        with SQLiteResearchRepository(self.db_path) as writer:
            def commit_bridge(**kwargs: object) -> tuple[ArticleRelationship, ...]:
                writer.append_evidence(
                    make_evidence(
                        "article-d",
                        family_id="synthetic-family-article-d",
                        content="Synthetic shared article.\r\n半導体 e\u0301",
                    )
                )
                writer.append_article_relationship(
                    make_relationship("concurrent-bridge", "article-b", "article-d")
                )
                return existing_query(**kwargs)

            with patch.object(self.repo, "list_article_relationships", side_effect=commit_bridge):
                self.assertEqual(self.repo.list_article_families(as_of=timestamp(3)), before)
        after = self.repo.list_article_families(as_of=timestamp(3))
        self.assertIn(("article-a", "article-b", "article-d"), {f.evidence_ids for f in after})
        self.assertFalse(self.repo._connection.in_transaction)


class ArticleFamilyServiceTests(unittest.TestCase):
    setUp = ArticleFamilyRepositoryTests.setUp
    tearDown = ArticleFamilyRepositoryTests.tearDown

    def record(self, evidence_ids: tuple[str, ...], *, day: int = 2) -> tuple[AppendResult, ...]:
        return ArticleFamilyService(self.repo).record_exact_copies(
            evidence_ids,
            observed_at=timestamp(day),
            available_to_model_at=timestamp(day + 1),
        )

    def ingest_synthetic(
        self, source_id: str, evidence_id: str, *, redistribution: bool = False
    ) -> tuple[SourceDefinition, IngestionEnvelope]:
        uses = (SourceUse.RAW_STORAGE, SourceUse.INTERNAL_RESEARCH)
        if redistribution:
            uses += (SourceUse.REDISTRIBUTION,)
        source = SourceDefinition(
            source_id=source_id,
            source_version_id=f"{source_id}-policy-1",
            source_name=f"Synthetic {source_id}",
            source_tier=SourceTier.HIGH_TRUST_NEWS,
            source_type=SourceType.NEWS_PROVIDER,
            is_primary=False,
            license_class=LicenseClass.SYNTHETIC,
            allowed_uses=uses,
            license_reference=f"synthetic-terms-{source_id}",
            redistribution_constraints=(
                "Synthetic redistribution permitted."
                if redistribution else "Synthetic redistribution prohibited."
            ),
            cadence="event-driven",
            active_from=timestamp(1, 0),
            retrieved_at=timestamp(1, 1),
            available_to_model_at=timestamp(1, 2),
            enabled=True,
            provider=f"synthetic-provider-{source_id}",
        )
        envelope = IngestionEnvelope(
            evidence_id=evidence_id,
            source_id=source.source_id,
            source_version_id=source.source_version_id,
            document_family_id=f"{source_id}:synthetic-story",
            evidence_status=EvidenceStatus.REPORTED,
            title="Synthetic wire report",
            raw_content="Synthetic identical wire article with retained provenance.",
            first_published_at=timestamp(1, 3),
            retrieved_at=timestamp(1, 4),
            available_to_model_at=timestamp(1, 5),
            adapter_name="synthetic-news-fixture",
            adapter_version="1",
            requested_uses=uses,
            provider_record_id=f"synthetic-record-{source_id}",
            metadata_json='{ "synthetic": true, "attribution": "explicit fixture" }',
        )
        self.repo.append_source_definition(source)
        IngestionService(self.repo).ingest(envelope)
        return source, envelope

    def test_deterministic_star_links_are_order_independent_and_idempotent(self) -> None:
        first = self.record(("article-c", "article-a", "article-b"))
        self.assertEqual(len(first), 2)
        self.assertTrue(all(result.inserted for result in first))
        relationships = self.repo.list_article_relationships()
        self.assertEqual(
            {(r.evidence_id, r.related_evidence_id) for r in relationships},
            {("article-a", "article-b"), ("article-a", "article-c")},
        )
        self.assertTrue(all(r.relation_type is ArticleRelationType.EXACT_COPY for r in relationships))
        self.assertTrue(all(r.basis_evidence_id is None for r in relationships))
        self.assertTrue(all(r.method and r.method_version for r in relationships))
        self.assertEqual(
            self.record(("article-b", "article-c", "article-a")),
            tuple(AppendResult(r.record_id, inserted=False) for r in first),
        )
        self.repo.close()
        self.repo = SQLiteResearchRepository(self.db_path)
        self.assertEqual(
            self.record(("article-a", "article-b", "article-c")),
            tuple(AppendResult(r.record_id, inserted=False) for r in first),
        )
        self.assertEqual(self.repo.list_article_relationships(), relationships)

    def test_service_uses_only_explicit_evidence_without_network(self) -> None:
        before = self.repo.list_evidence()
        with (
            patch("socket.create_connection", side_effect=AssertionError("network")),
            patch("urllib.request.urlopen", side_effect=AssertionError("network")),
        ):
            result = self.record(("article-a", "article-b", "basis"))
        self.assertEqual(len(result), 1)
        relationships = self.repo.list_article_relationships()
        self.assertEqual(len(relationships), 1)
        self.assertEqual(
            (relationships[0].evidence_id, relationships[0].related_evidence_id),
            ("article-a", "article-b"),
        )
        self.assertEqual(self.repo.list_evidence(), before)
        self.assertEqual(
            self.repo.list_article_relationships(relation_type=ArticleRelationType.DECLARED_SYNDICATION), ()
        )

    def test_independent_text_or_whitespace_and_unicode_variants_are_not_grouped(self) -> None:
        variants = (
            ("independent", "Another synthetic reporter describes the same event."),
            ("newline", "Synthetic shared article.\n半導体 e\u0301"),
            ("unicode", "Synthetic shared article.\r\n半導体 é"),
            ("trimmed", " Synthetic shared article.\r\n半導体 e\u0301 "),
        )
        for evidence_id, content in variants:
            record = make_evidence(evidence_id, family_id=evidence_id, content=content)
            # Matching titles do not imply either dependence or corroboration.
            self.repo.append_evidence(replace(record, title="Title for article-a"))
        self.assertEqual(self.record(("article-a", *(evidence_id for evidence_id, _ in variants))), ())
        self.assertEqual(self.repo.list_article_relationships(), ())

    def test_raw_content_is_checked_even_with_a_synthetic_hash_collision(self) -> None:
        with patch.object(EvidenceRecord, "sha256", return_value="0" * 64):
            for evidence_id, content in (("collision-a", "Synthetic one"), ("collision-b", "Synthetic two")):
                self.repo.append_evidence(
                    make_evidence(evidence_id, family_id=evidence_id, content=content)
                )
            self.assertEqual(self.record(("collision-a", "collision-b")), ())
            with self.assertRaises(ValueError):
                self.repo.append_article_relationship(
                    make_relationship(evidence_id="collision-a", related_evidence_id="collision-b")
                )
        self.assertEqual(self.repo.list_article_relationships(), ())

    def test_invalid_or_future_selected_evidence_prevents_every_write(self) -> None:
        self.repo.append_evidence(
            make_evidence("future", family_id="future", available_at=timestamp(4))
        )
        for selected, error in (
            (("article-a", "article-b", "unknown"), ReferentialIntegrityError),
            (("article-a", "article-b", "future"), PointInTimeIntegrityError),
            (("unknown",), ReferentialIntegrityError),
            (("future",), PointInTimeIntegrityError),
        ):
            with self.subTest(selected=selected):
                with self.assertRaises(error):
                    self.record(selected)
                self.assertEqual(self.repo.list_article_relationships(), ())

    def test_empty_singleton_and_no_match_inputs_do_not_create_relationships(self) -> None:
        for selected in ((), ("article-a",), ("article-a", "basis")):
            with self.subTest(selected=selected):
                self.assertEqual(self.record(selected), ())
        self.assertEqual(self.repo.list_article_relationships(), ())

    def test_service_validates_inputs_even_when_no_comparison_is_possible(self) -> None:
        for selected in (
            ["article-a", "article-b"], "article-a", None,
            ("article-a", "article-a"), ("",), (1,), ("bad\ud800",),
        ):
            with self.subTest(selected=repr(selected)):
                with self.assertRaises((ValueError, TypeError)):
                    self.record(selected)
        for times in (
            {"observed_at": timestamp(2).replace(tzinfo=None), "available_to_model_at": timestamp(3)},
            {"observed_at": timestamp(3), "available_to_model_at": timestamp(2)},
            {"observed_at": None, "available_to_model_at": timestamp(3)},
            {"observed_at": timestamp(2), "available_to_model_at": "2026-01-03"},
        ):
            with self.subTest(times=times):
                with self.assertRaises((ValueError, TypeError)):
                    ArticleFamilyService(self.repo).record_exact_copies((), **times)
        self.assertEqual(self.repo.list_article_relationships(), ())

    def test_new_observation_gets_new_audit_identity_without_changing_earlier_run(self) -> None:
        first = self.record(("article-a", "article-b"))
        early_snapshot = self.repo.list_article_families(as_of=timestamp(3))
        second = self.record(("article-a", "article-b"), day=4)
        self.assertNotEqual(first[0].record_id, second[0].record_id)
        self.assertTrue(second[0].inserted)
        self.assertEqual(self.repo.list_article_families(as_of=timestamp(3)), early_snapshot)
        self.assertEqual(len(self.repo.list_article_relationships()), 2)

    def test_equivalent_timezones_have_identical_ids_but_fold_instants_do_not(self) -> None:
        service = ArticleFamilyService(self.repo)
        zone = ZoneInfo("America/New_York")
        observed = datetime(2026, 11, 1, 1, 30, tzinfo=zone, fold=0)
        available = datetime(2026, 11, 1, 1, 30, tzinfo=zone, fold=1)
        first = service.record_exact_copies(
            ("article-a", "article-b"), observed_at=observed, available_to_model_at=available
        )
        retry = service.record_exact_copies(
            ("article-b", "article-a"),
            observed_at=observed.astimezone(timezone.utc),
            available_to_model_at=available.astimezone(timezone.utc),
        )
        self.assertEqual(retry, (AppendResult(first[0].record_id, inserted=False),))
        later = service.record_exact_copies(
            ("article-a", "article-b"), observed_at=available, available_to_model_at=available
        )
        self.assertNotEqual(first[0].record_id, later[0].record_id)

    def test_retry_of_a_retracted_service_assertion_does_not_reactivate_it(self) -> None:
        first = self.record(("article-a", "article-b"))
        self.repo.append_article_relationship_retraction(
            make_retraction(relationship_id=first[0].record_id)
        )
        retry = self.record(("article-b", "article-a"))
        self.assertEqual(retry, (AppendResult(first[0].record_id, inserted=False),))
        self.assertEqual(self.repo.list_article_relationships(active_only=True), ())
        self.assertEqual(len(self.repo.list_article_relationships()), 1)
        self.assertEqual(len(self.repo.list_article_relationship_retractions()), 1)

    def test_canonical_ingestion_ids_are_required_for_endpoints_and_basis(self) -> None:
        _, envelope = self.ingest_synthetic("synthetic-source", "ingested-canonical")
        alias = replace(envelope, evidence_id="ingested-alias")
        result = IngestionService(self.repo).ingest(alias)
        self.assertEqual(result.duplicate_of, envelope.evidence_id)
        self.assertIsNotNone(self.repo.get_ingestion_envelope(alias.evidence_id))
        self.assertIsNone(self.repo.get_evidence(alias.evidence_id))
        with self.assertRaises(ReferentialIntegrityError):
            self.record((alias.evidence_id, "article-a"))
        for changes in (
            {"evidence_id": alias.evidence_id},
            {"related_evidence_id": alias.evidence_id},
            {"basis_evidence_id": alias.evidence_id},
        ):
            with self.subTest(changes=changes):
                declared = make_relationship(
                    relation_type=ArticleRelationType.DECLARED_SYNDICATION,
                    basis_evidence_id="basis",
                )
                with self.assertRaises(ReferentialIntegrityError):
                    self.repo.append_article_relationship(replace(declared, **changes))
        self.repo.append_article_relationship(make_relationship())
        with self.assertRaises(ReferentialIntegrityError):
            self.repo.append_article_relationship_retraction(
                make_retraction(basis_evidence_id=alias.evidence_id)
            )

    def test_cross_source_clustering_preserves_records_hashes_and_license_policies(self) -> None:
        restricted, restricted_envelope = self.ingest_synthetic("synthetic-restricted", "restricted-copy")
        permitted, permitted_envelope = self.ingest_synthetic(
            "synthetic-permitted", "permitted-copy", redistribution=True
        )
        original_evidence = self.repo.list_evidence()
        original_hashes = tuple(immutable_record_hash(e) for e in original_evidence)
        before_ingestion_rows = tuple(
            tuple(row) for row in self.repo._connection.execute(
                "SELECT * FROM ingestion_records ORDER BY requested_evidence_id"
            )
        )
        results = self.record((restricted_envelope.evidence_id, permitted_envelope.evidence_id))
        self.assertEqual(len(results), 1)
        self.assertEqual(self.repo.list_evidence(), original_evidence)
        self.assertEqual(tuple(immutable_record_hash(e) for e in self.repo.list_evidence()), original_hashes)
        self.assertEqual(
            tuple(tuple(row) for row in self.repo._connection.execute(
                "SELECT * FROM ingestion_records ORDER BY requested_evidence_id"
            )),
            before_ingestion_rows,
        )
        for source, envelope in ((restricted, restricted_envelope), (permitted, permitted_envelope)):
            self.assertEqual(self.repo.get_source_definition(source.source_id), source)
            self.assertEqual(self.repo.get_ingestion_envelope(envelope.evidence_id), envelope)
            self.assertEqual(len(self.repo.list_source_definitions(source.source_id)), 1)
        self.assertNotIn(SourceUse.REDISTRIBUTION, restricted.allowed_uses)
        self.assertNotIn(SourceUse.REDISTRIBUTION, restricted_envelope.requested_uses)
        self.assertIn(SourceUse.REDISTRIBUTION, permitted.allowed_uses)
        family = next(
            f for f in self.repo.list_article_families(as_of=timestamp(3)) if len(f.evidence_ids) == 2
        )
        self.assertEqual(family.evidence_ids, ("permitted-copy", "restricted-copy"))


if __name__ == "__main__":
    unittest.main()
