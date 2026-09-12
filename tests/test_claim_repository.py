from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
import tempfile
from threading import Barrier
import unittest

from causal_investment_engine import (
    EvidenceSpan, EvidenceStatus, LineageRelation, SQLiteResearchRepository,
    StructuredClaim,
)
from causal_investment_engine.repository import (
    ImmutableRecordConflict, PointInTimeIntegrityError, ReferentialIntegrityError,
)
from causal_investment_engine.repository.serialization import immutable_record_hash
from factories import make_evidence, timestamp


CONTENT = "Synthetic café 🚀 capacity.\r\nOutput is 10.\x00 Tail survives."


def make_span(
    evidence_id: str = "evidence-1", *, quote: str = "Output is 10.",
    content: str = CONTENT,
) -> EvidenceSpan:
    start = content.index(quote)
    return EvidenceSpan(evidence_id=evidence_id, start=start,
                        end=start + len(quote), quote=quote)


def make_claim(claim_id: str = "claim-1", **changes) -> StructuredClaim:
    values = dict(
        claim_id=claim_id, claim_family_id="capacity-claim", claim_type="capacity",
        statement="Synthetic output is ten units.", status=EvidenceStatus.REPORTED,
        spans=(make_span(),), information_cutoff=timestamp(1, 13),
        generated_at=timestamp(1, 14), available_to_model_at=timestamp(1, 15),
        extractor_version="supplied-fixture-v1", model_version="manual-v1",
        prompt_version="label-guide-v1", ontology_version="synthetic-ontology-v1",
        data_snapshot_id="synthetic-snapshot-v1",
    )
    values.update(changes)
    return StructuredClaim(**values)


def seed_claim_evidence(repo: SQLiteResearchRepository) -> None:
    repo.append_evidence(make_evidence("evidence-1", content=CONTENT))


class ClaimRepositoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = SQLiteResearchRepository()
        self.addCleanup(self.repo.close)
        seed_claim_evidence(self.repo)

    def test_round_trip_reopen_preserves_provenance_spans_and_hash(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "claims.sqlite3"
            record = make_claim(spans=(
                make_span(quote="🚀 capacity.\r\n"),
                make_span(quote="\x00 Tail survives."),
                make_span(),
            ))
            with SQLiteResearchRepository(database) as repo:
                seed_claim_evidence(repo)
                result = repo.append_claim(record)
                self.assertTrue(result.inserted)
                self.assertEqual(result.record_id, record.claim_id)
            with SQLiteResearchRepository(database) as repo:
                self.assertEqual(repo.get_claim(record.claim_id), record)
                self.assertEqual(repo.list_claims(), (record,))
                self.assertEqual(repo.get_claim(record.claim_id).evidence_ids,
                                 ("evidence-1",))
                stored = repo._connection.execute(
                    "SELECT record_hash FROM structured_claims"
                ).fetchone()[0]
                self.assertEqual(stored, immutable_record_hash(record))
                self.assertFalse(repo.append_claim(record).inserted)

    def test_exact_retries_are_idempotent_and_changed_payload_conflicts(self) -> None:
        record = make_claim()
        self.repo.append_claim(record)
        before = tuple(self.repo._connection.execute(
            "SELECT * FROM structured_claims"
        ).fetchone())
        for candidate in (record, self.repo.get_claim(record.claim_id)):
            self.assertFalse(self.repo.append_claim(candidate).inserted)
        for changes in (
            {"statement": "Different supplied interpretation"},
            {"prompt_version": "label-guide-v2"},
            {"spans": (make_span(quote="Synthetic café"),)},
        ):
            with self.subTest(changes=changes), self.assertRaises(ImmutableRecordConflict):
                self.repo.append_claim(replace(record, **changes))
        self.assertEqual(before, tuple(self.repo._connection.execute(
            "SELECT * FROM structured_claims"
        ).fetchone()))

    def test_visibility_uses_claim_availability_inclusive(self) -> None:
        record = make_claim()
        self.repo.append_claim(record)
        for cutoff in (record.information_cutoff, record.generated_at,
                       record.available_to_model_at - timedelta(microseconds=1)):
            with self.subTest(cutoff=cutoff):
                self.assertIsNone(self.repo.get_claim(record.claim_id, as_of=cutoff))
                self.assertEqual(self.repo.list_claims(as_of=cutoff), ())
        self.assertEqual(self.repo.get_claim(
            record.claim_id, as_of=record.available_to_model_at
        ), record)
        self.assertEqual(self.repo.list_claims(
            as_of=record.available_to_model_at
        ), (record,))

    def test_unknown_evidence_and_duplicate_alias_are_rejected(self) -> None:
        evidence = self.repo.get_evidence("evidence-1")
        alias = replace(evidence, evidence_id="duplicate-input")
        self.assertEqual(self.repo.append_evidence(alias).record_id, "evidence-1")
        for identifier in ("absent", "duplicate-input"):
            with self.subTest(identifier=identifier), self.assertRaises(ReferentialIntegrityError):
                self.repo.append_claim(make_claim(spans=(make_span(identifier),)))
        self.assertEqual(self.repo.list_claims(), ())

    def test_evidence_available_after_cutoff_is_rejected_despite_publication(self) -> None:
        future = replace(make_evidence(
            "late", content=CONTENT, family_id="later-family", available_at=timestamp(2)
        ), first_published_at=timestamp(1))
        self.repo.append_evidence(future)
        candidate = make_claim(
            spans=(make_span("late"),), generated_at=timestamp(3),
            available_to_model_at=timestamp(3, 13),
        )
        with self.assertRaises(PointInTimeIntegrityError):
            self.repo.append_claim(candidate)
        self.assertEqual(self.repo.list_claims(), ())
        self.assertTrue(self.repo.append_claim(replace(
            candidate, information_cutoff=future.available_to_model_at
        )).inserted)

    def test_matching_quote_at_wrong_offset_and_out_of_bounds_are_rejected(self) -> None:
        span = make_span()
        wrong = (
            replace(span, quote="Output is 99."),
            replace(span, start=span.start + 1, end=span.end + 1),
            EvidenceSpan("evidence-1", len(CONTENT), len(CONTENT) + 4, "Tail"),
            EvidenceSpan("evidence-1", 999, 1003, "Tail"),
        )
        for bad_span in wrong:
            with self.subTest(span=bad_span), self.assertRaises(ReferentialIntegrityError):
                self.repo.append_claim(make_claim(spans=(bad_span,)))
        self.assertEqual(self.repo.list_claims(), ())

    def test_spans_preserve_unicode_line_endings_and_content_after_nul(self) -> None:
        spans = (make_span(quote="café 🚀"), make_span(quote="capacity.\r\nOutput"),
                 make_span(quote="Tail survives."))
        record = make_claim(spans=spans)
        self.repo.append_claim(record)
        self.assertEqual(self.repo.get_claim(record.claim_id).spans, spans)
        # UTF-8 byte positions differ from Unicode code-point positions.
        start = len(CONTENT[:spans[-1].start].encode("utf-8"))
        byte_offset_span = EvidenceSpan("evidence-1", start,
                                        start + len(spans[-1].quote), spans[-1].quote)
        with self.assertRaises(ReferentialIntegrityError):
            self.repo.append_claim(make_claim("wrong-offset", claim_family_id="another",
                                              spans=(byte_offset_span,)))

    def test_all_references_and_spans_must_pass_before_any_claim_write(self) -> None:
        for spans in (
            (make_span(), make_span("missing")),
            (make_span(), replace(make_span(quote="Synthetic"), quote="Incorrect")),
        ):
            with self.subTest(spans=spans), self.assertRaises(ReferentialIntegrityError):
                self.repo.append_claim(make_claim(spans=spans))
        self.assertEqual(self.repo.list_claims(), ())

    def test_forged_stored_evidence_content_hash_is_rejected(self) -> None:
        values = dict(self.repo._connection.execute(
            "SELECT * FROM evidence_records WHERE evidence_id = 'evidence-1'"
        ).fetchone())
        values.update(evidence_id="forged", document_family_id="forged-family",
                      raw_content=CONTENT + " changed")
        self.repo._connection.execute(
            f"INSERT INTO evidence_records ({', '.join(values)}) "
            f"VALUES ({', '.join('?' for _ in values)})", tuple(values.values()),
        )
        with self.assertRaisesRegex(ValueError, "content_hash"):
            self.repo.append_claim(make_claim(spans=(make_span("forged"),)))
        self.assertEqual(self.repo.list_claims(), ())

    def test_one_root_per_family_and_explicit_same_family_parent(self) -> None:
        self.repo.append_claim(make_claim())
        with self.assertRaises(ImmutableRecordConflict):
            self.repo.append_claim(make_claim("second-root"))
        for parent, family in (("missing", "capacity-claim"), ("claim-1", "other")):
            with self.subTest(parent=parent), self.assertRaises(ReferentialIntegrityError):
                self.repo.append_claim(make_claim(
                    "revision", claim_family_id=family, parent_claim_id=parent,
                    lineage_relation=LineageRelation.UPDATE,
                    information_cutoff=timestamp(2), generated_at=timestamp(2, 13),
                    available_to_model_at=timestamp(2, 14),
                ))
        self.assertEqual(len(self.repo.list_claims()), 1)

    def test_parent_must_be_available_at_child_cutoff(self) -> None:
        parent = make_claim()
        self.repo.append_claim(parent)
        child = make_claim(
            "revision", parent_claim_id=parent.claim_id,
            lineage_relation=LineageRelation.CORRECTION,
            information_cutoff=parent.generated_at, generated_at=timestamp(1, 16),
            available_to_model_at=timestamp(1, 17),
        )
        with self.assertRaises(PointInTimeIntegrityError):
            self.repo.append_claim(child)
        self.assertTrue(self.repo.append_claim(replace(
            child, information_cutoff=parent.available_to_model_at
        )).inserted)

    def test_correction_denial_confirmation_and_branches_preserve_history(self) -> None:
        root = make_claim()
        records = [root]
        for day, name, status, relation in (
            (2, "correction", EvidenceStatus.REPORTED, LineageRelation.CORRECTION),
            (3, "denial", EvidenceStatus.DENIED, LineageRelation.DENIAL),
            (4, "confirmation", EvidenceStatus.CONFIRMED, LineageRelation.CONFIRMATION),
            (5, "supersession", EvidenceStatus.SUPERSEDED, LineageRelation.SUPERSESSION),
        ):
            records.append(make_claim(
                name, statement=f"Synthetic {name} declaration", status=status,
                parent_claim_id=root.claim_id, lineage_relation=relation,
                information_cutoff=timestamp(day), generated_at=timestamp(day, 13),
                available_to_model_at=timestamp(day, 14),
            ))
        self.repo.append_claims(tuple(records))
        self.assertEqual(self.repo.list_claims(claim_family_id=root.claim_family_id),
                         tuple(records))
        self.assertEqual(self.repo.list_claims(as_of=timestamp(1, 16)), (root,))
        self.assertEqual(self.repo.get_claim(root.claim_id), root)
        self.assertFalse(self.repo.append_claim(root).inserted)

    def test_list_filter_sort_and_unknown_ids(self) -> None:
        records = (
            make_claim("z", claim_family_id="z", generated_at=timestamp(1, 13)),
            make_claim("b", claim_family_id="b"),
            make_claim("a", claim_family_id="a"),
        )
        self.repo.append_claims(records)
        self.assertEqual(tuple(c.claim_id for c in self.repo.list_claims()), ("z", "a", "b"))
        self.assertEqual(self.repo.list_claims(claim_family_id="b"), (records[1],))
        self.assertIsNone(self.repo.get_claim("missing"))
        self.assertEqual(self.repo.list_claims(claim_family_id="missing"), ())

    def test_invalid_query_inputs_fail(self) -> None:
        for value in ("", " ", 3):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.repo.get_claim(value)
            with self.subTest(family=value), self.assertRaises(ValueError):
                self.repo.list_claims(claim_family_id=value)
        for cutoff in ("2026-01-01", timestamp(1).replace(tzinfo=None), 42):
            with self.subTest(cutoff=cutoff), self.assertRaises(ValueError):
                self.repo.get_claim("missing", as_of=cutoff)
            with self.subTest(list_cutoff=cutoff), self.assertRaises(ValueError):
                self.repo.list_claims(as_of=cutoff)

    def test_atomic_batch_late_failure_rolls_back_valid_prefix(self) -> None:
        valid = make_claim()
        invalid = make_claim("bad", claim_family_id="bad", spans=(make_span("missing"),))
        with self.assertRaises(ReferentialIntegrityError):
            self.repo.append_claims((valid, invalid))
        self.assertEqual(self.repo.list_claims(), ())
        results = self.repo.append_claims((valid,))
        self.assertTrue(results[0].inserted)
        self.assertFalse(self.repo.append_claims((valid,))[0].inserted)

    def test_batch_existing_retry_and_new_failure_preserve_prior_records(self) -> None:
        root = make_claim()
        self.repo.append_claim(root)
        next_record = make_claim("new", claim_family_id="new")
        conflicting = replace(root, statement="Changed same ID")
        with self.assertRaises(ImmutableRecordConflict):
            self.repo.append_claims((next_record, conflicting))
        self.assertEqual(self.repo.list_claims(), (root,))

    def test_batch_requires_typed_tuple_with_unique_ids(self) -> None:
        record = make_claim()
        for values in ((), [record], (record, record), (record, object()), "claims"):
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.repo.append_claims(values)
        with self.assertRaises(ValueError):
            self.repo.append_claim(object())
        self.assertEqual(self.repo.list_claims(), ())

    def test_batch_parent_must_come_before_child_and_rollback_is_complete(self) -> None:
        root = make_claim()
        child = make_claim("child", parent_claim_id=root.claim_id,
                           lineage_relation=LineageRelation.REFINEMENT,
                           information_cutoff=timestamp(2), generated_at=timestamp(2),
                           available_to_model_at=timestamp(2))
        with self.assertRaises(ReferentialIntegrityError):
            self.repo.append_claims((child, root))
        self.assertEqual(self.repo.list_claims(), ())
        self.assertEqual(tuple(r.inserted for r in self.repo.append_claims((root, child))),
                         (True, True))

    def test_caller_transaction_survives_success_and_failure(self) -> None:
        connection = self.repo._connection
        connection.execute("CREATE TABLE caller_records (value TEXT)")
        connection.execute("INSERT INTO caller_records VALUES ('pending')")
        self.repo.append_claim(make_claim())
        with self.assertRaises(ReferentialIntegrityError):
            self.repo.append_claims((
                make_claim("new", claim_family_id="new"),
                make_claim("bad", claim_family_id="bad", spans=(make_span("absent"),)),
            ))
        self.assertTrue(connection.in_transaction)
        self.assertEqual([r[0] for r in connection.execute("SELECT * FROM caller_records")],
                         ["pending"])
        self.assertEqual(tuple(c.claim_id for c in self.repo.list_claims()), ("claim-1",))
        connection.rollback()
        self.assertEqual(self.repo.list_claims(), ())
        self.assertEqual(list(connection.execute("SELECT * FROM caller_records")), [])


class ClaimConcurrencyTests(unittest.TestCase):
    def test_concurrent_retries_and_competing_roots(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "concurrent.sqlite3"
            with SQLiteResearchRepository(database) as repo:
                seed_claim_evidence(repo)
            barrier = Barrier(2)

            def append_same(_):
                with SQLiteResearchRepository(database) as repo:
                    barrier.wait(timeout=10)
                    return repo.append_claim(make_claim()).inserted

            with ThreadPoolExecutor(max_workers=2) as executor:
                self.assertEqual(sorted(executor.map(append_same, range(2))), [False, True])

            def append_competing(index):
                with SQLiteResearchRepository(database) as repo:
                    barrier.wait(timeout=10)
                    try:
                        return repo.append_claim(make_claim(
                            f"competing-{index}", claim_family_id="competing-family"
                        )).inserted
                    except ImmutableRecordConflict:
                        return False

            with ThreadPoolExecutor(max_workers=2) as executor:
                self.assertEqual(sorted(executor.map(append_competing, range(2))),
                                 [False, True])
            with SQLiteResearchRepository(database) as repo:
                self.assertEqual(len(repo.list_claims()), 2)


if __name__ == "__main__":
    unittest.main()
