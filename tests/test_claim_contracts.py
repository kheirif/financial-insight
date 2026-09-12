from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta, timezone
import json
import unittest
from zoneinfo import ZoneInfo

from causal_investment_engine import (
    ClaimExtractionService, EvidenceSpan, EvidenceStatus, LineageRelation,
    StructuredClaim,
)
from causal_investment_engine.repository.serialization import canonical_record_json


T = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)


def claim(**changes):
    values = dict(
        claim_id="claim-1", claim_family_id="family-1", claim_type="capacity",
        statement="Synthetic issuer reported a new line.",
        status=EvidenceStatus.REPORTED,
        spans=(EvidenceSpan("evidence-1", 0, 5, "新线 🧪。"),),
        information_cutoff=T, generated_at=T + timedelta(minutes=1),
        available_to_model_at=T + timedelta(minutes=2),
        extractor_version="supplied-v1", model_version="manual-fixture-v1",
        prompt_version="manual-instructions-v1", ontology_version="synthetic-v1",
        data_snapshot_id="snapshot-1",
    )
    values.update(changes)
    return StructuredClaim(**values)


class RecordingRepository:
    def __init__(self):
        self.calls = []

    def append_claims(self, records):
        self.calls.append(records)
        return records


class ClaimContractTests(unittest.TestCase):
    def test_records_and_spans_are_frozen(self):
        record = claim()
        with self.assertRaises(FrozenInstanceError):
            record.statement = "changed"
        with self.assertRaises(FrozenInstanceError):
            record.spans[0].quote = "changed"

    def test_code_points_preserve_unicode_and_embedded_null(self):
        quote = "e\u0301\x00🧪\r\n"
        span = EvidenceSpan("id", 9, 9 + len(quote), quote)
        self.assertEqual(span.quote, quote)
        with self.assertRaises(ValueError):
            EvidenceSpan("id", 0, len(quote.encode("utf-8")), quote)

    def test_span_offsets_are_strict(self):
        for start, end in ((True, 2), (0, False), (0.0, 1), (0, 1.0), (-1, 1),
                           (1, 1), (2, 1), ("0", 1), (0, None)):
            with self.subTest(start=start, end=end), self.assertRaises(ValueError):
                EvidenceSpan("id", start, end, "a")

    def test_span_requires_nonblank_utf8_id_and_exact_quote_length(self):
        for field, value in (("evidence_id", " "), ("evidence_id", "\ud800"),
                             ("quote", " "), ("quote", "\udfff"),
                             ("quote", "ab"), ("quote", None)):
            values = dict(evidence_id="id", start=0, end=1, quote="a")
            values[field] = value
            with self.subTest(field=field, value=repr(value)), self.assertRaises(ValueError):
                EvidenceSpan(**values)

    def test_spans_require_immutable_nonempty_unique_typed_tuple(self):
        span = claim().spans[0]
        for spans in ([], [span], (), (span, span), ("span",), None):
            with self.subTest(spans=spans), self.assertRaises(ValueError):
                claim(spans=spans)

    def test_evidence_ids_preserve_first_citation_order(self):
        spans = (EvidenceSpan("b", 0, 1, "a"), EvidenceSpan("a", 1, 2, "b"),
                 EvidenceSpan("b", 2, 3, "c"))
        record = claim(spans=spans)
        self.assertEqual(record.spans, spans)
        self.assertEqual(record.evidence_ids, ("b", "a"))

    def test_claim_text_and_provenance_require_nonblank_utf8(self):
        for field in ("claim_id", "claim_family_id", "claim_type", "statement",
                      "extractor_version", "model_version", "prompt_version",
                      "ontology_version", "data_snapshot_id"):
            for value in (None, 1, " ", "\ud800"):
                with self.subTest(field=field, value=repr(value)), self.assertRaises(ValueError):
                    claim(**{field: value})

    def test_types_and_statuses_remain_supplied_declarations(self):
        for status in EvidenceStatus:
            kwargs = dict(status=status)
            if status is EvidenceStatus.DENIED:
                kwargs.update(parent_claim_id="parent", lineage_relation=LineageRelation.DENIAL)
            self.assertIs(claim(**kwargs).status, status)
        self.assertEqual(claim(claim_type="unresolved-caller-label").claim_type,
                         "unresolved-caller-label")
        with self.assertRaises(ValueError):
            claim(status="reported")

    def test_lineage_is_paired_explicit_and_not_self_referential(self):
        for changes in (
            {"parent_claim_id": "parent"},
            {"lineage_relation": LineageRelation.UPDATE},
            {"parent_claim_id": "claim-1", "lineage_relation": LineageRelation.UPDATE},
            {"parent_claim_id": " ", "lineage_relation": LineageRelation.UPDATE},
            {"parent_claim_id": "p", "lineage_relation": "update"},
            {"parent_claim_id": "p", "lineage_relation": LineageRelation.SYNDICATION},
            {"parent_claim_id": "p", "lineage_relation": LineageRelation.TRANSLATION},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                claim(**changes)

    def test_status_lineage_invariants(self):
        for status, relation in (
            (EvidenceStatus.DENIED, None),
            (EvidenceStatus.DENIED, LineageRelation.CORRECTION),
            (EvidenceStatus.REPORTED, LineageRelation.DENIAL),
            (EvidenceStatus.REPORTED, LineageRelation.CONFIRMATION),
            (EvidenceStatus.REPORTED, LineageRelation.SUPERSESSION),
        ):
            with self.subTest(status=status, relation=relation), self.assertRaises(ValueError):
                claim(status=status, lineage_relation=relation,
                      parent_claim_id="p" if relation else None)

    def test_revisions_do_not_mutate_original_claim(self):
        original = claim()
        revised = replace(original, claim_id="claim-2", parent_claim_id=original.claim_id,
                          lineage_relation=LineageRelation.CORRECTION, statement="Corrected.")
        self.assertNotEqual(original.statement, revised.statement)
        self.assertIsNone(original.parent_claim_id)

    def test_timestamps_are_aware_datetimes(self):
        for field in ("information_cutoff", "generated_at", "available_to_model_at"):
            for value in (T.replace(tzinfo=None), "2026-01-01", None, 1):
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    claim(**{field: value})

    def test_time_ordering_and_equal_instants(self):
        self.assertEqual(claim(generated_at=T, available_to_model_at=T).generated_at, T)
        with self.assertRaises(ValueError):
            claim(generated_at=T - timedelta(seconds=1))
        with self.assertRaises(ValueError):
            claim(available_to_model_at=T)

    def test_daylight_saving_fold_uses_absolute_instants(self):
        zone = ZoneInfo("America/New_York")
        cutoff = datetime(2026, 11, 1, 1, 45, tzinfo=zone, fold=0)
        generated = datetime(2026, 11, 1, 1, 15, tzinfo=zone, fold=1)
        record = claim(information_cutoff=cutoff, generated_at=generated,
                       available_to_model_at=generated)
        self.assertEqual(record.generated_at - record.information_cutoff, timedelta(minutes=30))
        self.assertIs(record.generated_at.tzinfo, timezone.utc)
        with self.assertRaises(ValueError):
            claim(information_cutoff=generated, generated_at=cutoff,
                  available_to_model_at=generated)


class SuppliedClaimParserTests(unittest.TestCase):
    def setUp(self):
        self.repository = RecordingRepository()
        self.service = ClaimExtractionService(self.repository)
        self.document = json.loads(canonical_record_json(claim()))

    def payload(self, claims=None, **changes):
        result = {"schema_version": "1", "claims": [self.document] if claims is None else claims}
        result.update(changes)
        return json.dumps(result)

    def test_json_round_trip_preserves_exact_values(self):
        self.assertEqual(self.service.submit_json(self.payload()), (claim(),))
        self.assertEqual(self.repository.calls, [(claim(),)])

    def test_omitted_optional_fields_default_to_none(self):
        self.document.pop("parent_claim_id")
        self.document.pop("lineage_relation")
        self.assertEqual(self.service.submit_json(self.payload()), (claim(),))

    def test_explicit_revision_parses_enum_and_utc(self):
        self.document.update(claim_id="claim-2", parent_claim_id="claim-1",
                             lineage_relation="denial", status="denied",
                             information_cutoff="2026-01-01T07:00:00-05:00")
        record = self.service.submit_json(self.payload())[0]
        self.assertIs(record.lineage_relation, LineageRelation.DENIAL)
        self.assertEqual(record.information_cutoff, T)

    def test_envelope_requires_exact_schema_and_fields(self):
        for payload in ("null", "[]", "{}", self.payload(extra=True),
                        self.payload(schema_version=1), self.payload(schema_version="2"),
                        self.payload(claims={}), self.payload(claims=[])):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                self.service.submit_json(payload)
        self.assertEqual(self.repository.calls, [])

    def test_duplicate_json_keys_rejected_at_every_level(self):
        payload = self.payload()
        for original, duplicate in (
            ('"schema_version": "1"', '"schema_version": "1", "schema_version": "1"'),
            ('"status": "reported"', '"status": "reported", "status": "confirmed"'),
            ('"start": 0', '"start": 0, "start": 0'),
        ):
            with self.subTest(original=original), self.assertRaises(ValueError):
                self.service.submit_json(payload.replace(original, duplicate))
        self.assertEqual(self.repository.calls, [])

    def test_unknown_or_missing_claim_and_span_fields_are_rejected(self):
        for key in tuple(self.document):
            if key in ("parent_claim_id", "lineage_relation"):
                continue
            changed = dict(self.document)
            del changed[key]
            with self.subTest(missing=key), self.assertRaises(ValueError):
                self.service.submit_json(self.payload([changed]))
        for changed in (dict(self.document, confidence=0.9),
                        dict(self.document, spans=[dict(self.document["spans"][0], content_hash="x")]),
                        dict(self.document, spans=[{"evidence_id": "id"}])):
            with self.assertRaises(ValueError):
                self.service.submit_json(self.payload([changed]))
        self.assertEqual(self.repository.calls, [])

    def test_invalid_json_and_nonfinite_constants_never_reach_repository(self):
        for payload in ("", " ", b"{}", "{", "NaN", "Infinity", "-Infinity",
                        self.payload().replace('"start": 0', '"start": NaN')):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                self.service.submit_json(payload)
        self.assertEqual(self.repository.calls, [])

    def test_invalid_types_and_values_are_rejected(self):
        for key, value in (
            ("status", 1), ("status", "certain"), ("lineage_relation", 1),
            ("spans", {}), ("spans", [None]), ("statement", "\ud800"),
            ("generated_at", 0), ("generated_at", "2026-01-01T12:00:00"),
            ("generated_at", "yesterday"), ("parent_claim_id", False),
        ):
            with self.subTest(key=key, value=repr(value)), self.assertRaises(ValueError):
                self.service.submit_json(self.payload([dict(self.document, **{key: value})]))
        self.assertEqual(self.repository.calls, [])

    def test_whole_batch_is_parsed_before_any_append(self):
        invalid = dict(self.document, claim_id="claim-2", status="invented")
        with self.assertRaises(ValueError):
            self.service.submit_json(self.payload([self.document, invalid]))
        self.assertEqual(self.repository.calls, [])

    def test_duplicate_ids_rejected_even_for_identical_payload(self):
        with self.assertRaises(ValueError):
            self.service.submit_json(self.payload([self.document, self.document]))
        with self.assertRaises(ValueError):
            self.service.submit((claim(), claim()))
        self.assertEqual(self.repository.calls, [])

    def test_typed_submission_requires_nonempty_tuple_of_claims(self):
        for value in (None, [], [claim()], (), ("claim",)):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.service.submit(value)
        self.assertEqual(self.repository.calls, [])


if __name__ == "__main__":
    unittest.main()
