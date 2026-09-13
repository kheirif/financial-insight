from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta, timezone
import unittest
from zoneinfo import ZoneInfo

from causal_investment_engine.assemblies import EventAssembly, EventAssemblyService
from causal_investment_engine.repository import AppendResult
from causal_investment_engine.repository.serialization import immutable_record_hash
from factories import make_event


T = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
REFERENCE_FIELDS = ("claim_ids", "mention_ids", "entity_version_ids", "review_ids", "evidence_ids")
TIME_FIELDS = ("information_cutoff", "generated_at", "available_to_model_at")


def make_assembly(**changes):
    values = dict(
        assembly_id="assembly-1", event_id="event-1", claim_ids=("claim-1",),
        mention_ids=("mention-1",), entity_version_ids=("entity-1-v1",), review_ids=(),
        evidence_ids=("evidence-1",), information_cutoff=T,
        generated_at=T + timedelta(minutes=1), available_to_model_at=T + timedelta(minutes=2),
        method_version="synthetic-assembly-v1", model_version="manual-assembly-v1",
        prompt_version="not_applicable_manual_assembly", ontology_version="synthetic-v1",
        data_snapshot_id="synthetic-snapshot-v1",
    )
    values.update(changes)
    return EventAssembly(**values)


class EventAssemblyContractTests(unittest.TestCase):
    def test_record_is_frozen_and_changed_pins_create_a_distinct_record(self):
        original = make_assembly()
        with self.assertRaises(FrozenInstanceError):
            original.claim_ids = ("later-claim",)
        revised = replace(original, assembly_id="assembly-2", review_ids=("review-1",))
        self.assertEqual(original.review_ids, ())
        self.assertEqual(revised.review_ids, ("review-1",))
        self.assertNotEqual(immutable_record_hash(original), immutable_record_hash(revised))

    def test_identifiers_and_provenance_require_nonblank_utf8_text(self):
        for field in (
            "assembly_id", "event_id", "method_version", "model_version",
            "prompt_version", "ontology_version", "data_snapshot_id",
        ):
            for value in ("", " ", None, True, 1, "\ud800"):
                with self.subTest(field=field, value=repr(value)), self.assertRaises(ValueError):
                    make_assembly(**{field: value})
        exact = "  Synthetic É\r\n🧪  "
        self.assertEqual(make_assembly(method_version=exact).method_version, exact)

    def test_reference_tuples_are_unique_sorted_and_hash_equivalent(self):
        unsorted = make_assembly(**{field: ("z", "a") for field in REFERENCE_FIELDS})
        sorted_record = make_assembly(**{field: ("a", "z") for field in REFERENCE_FIELDS})
        for field in REFERENCE_FIELDS:
            self.assertEqual(getattr(unsorted, field), ("a", "z"))
        self.assertEqual(unsorted, sorted_record)
        self.assertEqual(immutable_record_hash(unsorted), immutable_record_hash(sorted_record))

    def test_reference_values_require_immutable_unique_nonblank_utf8_strings(self):
        for field in REFERENCE_FIELDS:
            for value in ([], ["a"], None, "a", ("a", "a"), (1,), (True,), (" ",), ("\ud800",)):
                with self.subTest(field=field, value=repr(value)), self.assertRaises(ValueError):
                    make_assembly(**{field: value})

    def test_only_review_references_may_be_empty(self):
        self.assertEqual(make_assembly(review_ids=()).review_ids, ())
        for field in REFERENCE_FIELDS:
            if field != "review_ids":
                with self.subTest(field=field), self.assertRaises(ValueError):
                    make_assembly(**{field: ()})

    def test_timestamps_require_aware_datetime_values(self):
        for field in TIME_FIELDS:
            for value in (None, T.replace(tzinfo=None), "today", 1):
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    make_assembly(**{field: value})

    def test_cutoff_generation_and_model_availability_are_ordered(self):
        for changes in (
            {"information_cutoff": T + timedelta(minutes=2)},
            {"generated_at": T - timedelta(microseconds=1)},
            {"available_to_model_at": T},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                make_assembly(**changes)
        record = make_assembly(generated_at=T, available_to_model_at=T)
        self.assertTrue(all(getattr(record, field) == T for field in TIME_FIELDS))

    def test_equivalent_timezone_inputs_have_identical_utc_values_and_hashes(self):
        original = make_assembly()
        offset = timezone(timedelta(hours=5, minutes=30))
        record = make_assembly(**{
            field: getattr(original, field).astimezone(offset) for field in TIME_FIELDS
        })
        self.assertEqual(record, original)
        self.assertEqual(immutable_record_hash(record), immutable_record_hash(original))
        for field in TIME_FIELDS:
            self.assertIs(getattr(record, field).tzinfo, timezone.utc)

    def test_timestamp_order_uses_actual_instants_across_dst_fold(self):
        zone = ZoneInfo("America/New_York")
        first = datetime(2026, 11, 1, 1, 45, tzinfo=zone, fold=0)
        later = datetime(2026, 11, 1, 1, 15, tzinfo=zone, fold=1)
        record = make_assembly(information_cutoff=first, generated_at=later, available_to_model_at=later)
        self.assertEqual(record.generated_at - record.information_cutoff, timedelta(minutes=30))
        with self.assertRaises(ValueError):
            make_assembly(information_cutoff=later, generated_at=first, available_to_model_at=later)


class EventAssemblyServiceTests(unittest.TestCase):
    def test_service_rejects_untyped_inputs_before_the_repository(self):
        class Recorder:
            def __init__(self):
                self.calls = []

            def append_event_assembly(self, event, assembly):
                self.calls.append((event, assembly))
                return AppendResult(record_id=assembly.assembly_id, inserted=True)

        repository = Recorder()
        service = EventAssemblyService(repository)
        event = make_event("event-1", ("evidence-1",))
        assembly = make_assembly()
        for supplied_event, supplied_assembly in (
            (None, assembly), ("event-1", assembly), ({}, assembly),
            (event, None), (event, "assembly-1"), (event, {}),
        ):
            with self.subTest(event=supplied_event, assembly=supplied_assembly), self.assertRaises(ValueError):
                service.submit(supplied_event, supplied_assembly)
        self.assertEqual(repository.calls, [])
        result = service.submit(event, assembly)
        self.assertEqual(repository.calls, [(event, assembly)])
        self.assertEqual(result, AppendResult(record_id=assembly.assembly_id, inserted=True))


if __name__ == "__main__":
    unittest.main()
