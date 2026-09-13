from dataclasses import FrozenInstanceError
from datetime import datetime, timedelta, timezone
import unittest
from zoneinfo import ZoneInfo

from causal_investment_engine import (
    ClaimMention, EntityDefinition, EntityResolutionService, EntityType,
    EvidenceSpan, MentionStatus,
)


T = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)


def entity(**changes):
    values = dict(
        entity_id="issuer-a", entity_version_id="issuer-a-v1", entity_type=EntityType.ISSUER,
        canonical_name="Synthetic Alpha", aliases=("ALPHA", "Alpha"),
        ontology_version="synthetic-v1", evidence_ids=("evidence-1",),
        observed_at=T, available_to_model_at=T, enabled=True,
    )
    values.update(changes)
    return EntityDefinition(**values)


def mention(**changes):
    values = dict(
        mention_id="mention-1", claim_id="claim-1", span=EvidenceSpan("evidence-1", 0, 5, "Alpha"),
        status=MentionStatus.UNRESOLVED, entity_version_ids=(),
        basis_evidence_ids=("evidence-1",), information_cutoff=T,
        generated_at=T + timedelta(minutes=1), available_to_model_at=T + timedelta(minutes=2),
        method="manual-label", method_version="1", ontology_version="synthetic-v1",
        data_snapshot_id="fixture-v1",
    )
    values.update(changes)
    return ClaimMention(**values)


class EntityContractTests(unittest.TestCase):
    def test_frozen_contracts_and_canonical_tuple_sets(self):
        original = entity(aliases=("z", "a"), evidence_ids=("z", "a"))
        self.assertEqual(original.aliases, ("a", "z"))
        self.assertEqual(original.evidence_ids, ("a", "z"))
        self.assertEqual(original, entity(aliases=("a", "z"), evidence_ids=("a", "z")))
        with self.assertRaises(FrozenInstanceError):
            original.enabled = False
        record = mention(status=MentionStatus.AMBIGUOUS, entity_version_ids=("z", "a"))
        self.assertEqual(record.entity_version_ids, ("a", "z"))
        with self.assertRaises(FrozenInstanceError):
            record.status = MentionStatus.RESOLVED

    def test_entity_text_requires_exact_nonblank_utf8(self):
        for field in ("entity_id", "entity_version_id", "canonical_name", "ontology_version"):
            for value in (" ", None, 1, "\ud800"):
                with self.subTest(field=field, value=repr(value)), self.assertRaises(ValueError):
                    entity(**{field: value})
        self.assertEqual(entity(canonical_name=" É\r\n🧪 ").canonical_name, " É\r\n🧪 ")

    def test_entity_type_and_enabled_are_strict(self):
        for kind in EntityType:
            self.assertIs(entity(entity_type=kind).entity_type, kind)
        for value in ("issuer", None, 1):
            with self.subTest(value=value), self.assertRaises(ValueError):
                entity(entity_type=value)
        for value in (0, 1, "true", None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                entity(enabled=value)

    def test_entity_aliases_and_evidence_are_immutable_unique_strings(self):
        for field in ("aliases", "evidence_ids"):
            for value in (["a"], None, ("a", "a"), (1,), (" ",), ("\ud800",)):
                with self.subTest(field=field, value=repr(value)), self.assertRaises(ValueError):
                    entity(**{field: value})
        self.assertEqual(entity(aliases=()).aliases, ())
        with self.assertRaises(ValueError):
            entity(evidence_ids=())

    def test_entity_lineage_requires_valid_nonself_id(self):
        for value in ("issuer-a-v1", " ", 1, "\ud800"):
            with self.subTest(value=repr(value)), self.assertRaises(ValueError):
                entity(supersedes_entity_version_id=value)
        self.assertEqual(entity(supersedes_entity_version_id="parent").supersedes_entity_version_id,
                         "parent")

    def test_entity_times_must_be_aware_and_ordered(self):
        for field in ("observed_at", "available_to_model_at"):
            for value in (T.replace(tzinfo=None), "today", None):
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    entity(**{field: value})
        with self.assertRaises(ValueError):
            entity(available_to_model_at=T - timedelta(microseconds=1))
        self.assertEqual(entity().observed_at, entity().available_to_model_at)

    def test_entity_times_respect_daylight_saving_fold(self):
        zone = ZoneInfo("America/New_York")
        first = datetime(2026, 11, 1, 1, 45, tzinfo=zone, fold=0)
        later = datetime(2026, 11, 1, 1, 15, tzinfo=zone, fold=1)
        record = entity(observed_at=first, available_to_model_at=later)
        self.assertEqual(record.available_to_model_at - record.observed_at, timedelta(minutes=30))
        self.assertIs(record.observed_at.tzinfo, timezone.utc)
        with self.assertRaises(ValueError):
            entity(observed_at=later, available_to_model_at=first)

    def test_mention_status_requires_corresponding_candidate_count(self):
        valid = ((MentionStatus.UNRESOLVED, ()), (MentionStatus.RESOLVED, ("a",)),
                 (MentionStatus.AMBIGUOUS, ("a", "b")))
        for status, candidates in valid:
            self.assertEqual(mention(status=status, entity_version_ids=candidates).status, status)
        for status, candidates in (
            (MentionStatus.UNRESOLVED, ("a",)), (MentionStatus.RESOLVED, ()),
            (MentionStatus.RESOLVED, ("a", "b")), (MentionStatus.AMBIGUOUS, ()),
            (MentionStatus.AMBIGUOUS, ("a",)), ("unresolved", ()),
        ):
            with self.subTest(status=status, candidates=candidates), self.assertRaises(ValueError):
                mention(status=status, entity_version_ids=candidates)

    def test_mention_requires_exact_span_contract(self):
        for value in (None, "Alpha", {"quote": "Alpha"}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                mention(span=value)
        span = EvidenceSpan("evidence-1", 1, 5, "🧪 A\x00")
        self.assertEqual(mention(span=span).span, span)

    def test_mention_text_provenance_and_lineage_are_required(self):
        for field in ("mention_id", "claim_id", "method", "method_version",
                      "ontology_version", "data_snapshot_id", "supersedes_mention_id"):
            for value in (" ", 1, "\ud800"):
                with self.subTest(field=field, value=repr(value)), self.assertRaises(ValueError):
                    mention(**{field: value})
        with self.assertRaises(ValueError):
            mention(supersedes_mention_id="mention-1")

    def test_mention_candidate_and_basis_tuples_are_unique_utf8(self):
        for field in ("entity_version_ids", "basis_evidence_ids"):
            for value in ([], ["a"], ("a", "a"), (1,), ("\ud800",)):
                with self.subTest(field=field, value=repr(value)), self.assertRaises(ValueError):
                    mention(**{field: value})
        with self.assertRaises(ValueError):
            mention(basis_evidence_ids=())

    def test_mention_times_are_aware_and_ordered(self):
        for field in ("information_cutoff", "generated_at", "available_to_model_at"):
            for value in (None, T.replace(tzinfo=None), "today"):
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    mention(**{field: value})
        with self.assertRaises(ValueError):
            mention(information_cutoff=T + timedelta(minutes=2))
        with self.assertRaises(ValueError):
            mention(available_to_model_at=T)
        self.assertEqual(mention(generated_at=T, available_to_model_at=T).generated_at, T)


class MemoryRepository:
    def __init__(self, records=()):
        self.records = records
        self.reads = []
        self.writes = []

    def list_entities(self, *, as_of):
        self.reads.append(as_of)
        return self.records

    def append_claim_mentions(self, records):
        self.writes.append(records)
        return records


class EntityResolutionServiceTests(unittest.TestCase):
    def test_shared_alias_returns_candidates_without_resolving_or_writing(self):
        a = entity()
        b = entity(entity_id="issuer-b", entity_version_id="issuer-b-v1", canonical_name="Other")
        repo = MemoryRepository((a, b))
        service = EntityResolutionService(repo)
        self.assertEqual(service.candidates("Alpha", as_of=T, ontology_version="synthetic-v1"), (a, b))
        self.assertEqual(repo.reads, [T])
        self.assertEqual(repo.writes, [])

    def test_matching_is_exact_with_no_normalization_or_identity_inference(self):
        repo = MemoryRepository((entity(),))
        service = EntityResolutionService(repo)
        for value in ("alpha", " Alpha", "Alpha ", "Synthetic", "ＡＬＰＨＡ"):
            with self.subTest(value=value):
                self.assertEqual(service.candidates(value, as_of=T, ontology_version="synthetic-v1"), ())
        self.assertEqual(service.candidates("Synthetic Alpha", as_of=T,
                                            ontology_version="synthetic-v1"), (entity(),))
        self.assertEqual(repo.writes, [])

    def test_disabled_or_other_ontology_definitions_are_not_candidates(self):
        repo = MemoryRepository((entity(enabled=False), entity(ontology_version="v2")))
        self.assertEqual(EntityResolutionService(repo).candidates(
            "Alpha", as_of=T, ontology_version="synthetic-v1"
        ), ())

    def test_candidate_inputs_are_explicit_and_validated_before_read(self):
        repo = MemoryRepository()
        service = EntityResolutionService(repo)
        for kwargs in ({"mention_text": " "}, {"ontology_version": " "}, {"as_of": None},
                       {"as_of": T.replace(tzinfo=None)}, {"mention_text": "\ud800"}):
            fields = dict(mention_text="Alpha", ontology_version="synthetic-v1", as_of=T)
            fields.update(kwargs)
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                service.candidates(**fields)
        self.assertEqual(repo.reads, [])

    def test_only_explicit_unique_typed_decisions_are_submitted(self):
        repo = MemoryRepository()
        service = EntityResolutionService(repo)
        for records in ((), [], [mention()], (mention(), mention()), (None,)):
            with self.subTest(records=records), self.assertRaises(ValueError):
                service.submit(records)
        self.assertEqual(repo.writes, [])
        self.assertEqual(service.submit((mention(),)), (mention(),))
        self.assertEqual(repo.writes, [(mention(),)])


if __name__ == "__main__":
    unittest.main()
