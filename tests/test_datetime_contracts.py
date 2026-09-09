from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
import unittest
from zoneinfo import ZoneInfo

from causal_investment_engine.contracts import (
    CausalEdge,
    EvidenceRecord,
    Event,
    Forecast,
    Scenario,
)
from causal_investment_engine.repository.serialization import immutable_record_hash

from factories import make_edge, make_evidence, make_event, make_forecast, make_scenarios


def repeated_hour(minute: int, fold: int) -> datetime:
    return datetime(
        2026, 11, 1, 1, minute, tzinfo=ZoneInfo("America/New_York"), fold=fold
    )


def source_records() -> tuple[EvidenceRecord, Event]:
    return (
        make_evidence("synthetic-dst-evidence"),
        make_event("synthetic-dst-event", ("synthetic-dst-evidence",)),
    )


def analysis_records() -> tuple[CausalEdge, Scenario, Forecast]:
    return (make_edge(), make_scenarios()[0], make_forecast())


class SourceDatetimeContractTests(unittest.TestCase):
    def test_repeated_hour_cannot_hide_reversed_source_chronology(self) -> None:
        early = datetime(2026, 11, 1, 0, tzinfo=ZoneInfo("America/New_York"))
        late = repeated_hour(59, fold=1)
        # Both a backwards instant with increasing clock time and the exact
        # same clock reading must fail when the second occurrence comes first.
        for earlier, later in (
            (repeated_hour(45, fold=0), repeated_hour(15, fold=1)),
            (repeated_hour(30, fold=0), repeated_hour(30, fold=1)),
        ):
            cases = (
                (
                    "retrieved_at",
                    dict(first_published_at=later, retrieved_at=earlier),
                ),
                (
                    "available_to_model_at",
                    dict(retrieved_at=later, available_to_model_at=earlier),
                ),
                (
                    "last_updated_at",
                    dict(first_published_at=later, last_updated_at=earlier),
                ),
                (
                    "last_updated_at",
                    dict(last_updated_at=later, retrieved_at=earlier),
                ),
            )
            for original in source_records():
                base = replace(
                    original,
                    first_published_at=early,
                    last_updated_at=None,
                    retrieved_at=late,
                    available_to_model_at=late,
                )
                for field, changes in cases:
                    with self.subTest(
                        record=type(base).__name__, earlier=earlier, changes=changes
                    ):
                        with self.assertRaisesRegex(ValueError, field):
                            replace(base, **changes)

    def test_valid_source_chronology_can_cross_repeated_hour(self) -> None:
        early = datetime(2026, 11, 1, 0, tzinfo=ZoneInfo("America/New_York"))
        cases = (
            dict(
                first_published_at=repeated_hour(45, fold=0),
                last_updated_at=None,
                retrieved_at=repeated_hour(15, fold=1),
                available_to_model_at=repeated_hour(20, fold=1),
            ),
            dict(
                first_published_at=early,
                last_updated_at=None,
                retrieved_at=repeated_hour(45, fold=0),
                available_to_model_at=repeated_hour(15, fold=1),
            ),
            dict(
                first_published_at=repeated_hour(45, fold=0),
                last_updated_at=repeated_hour(15, fold=1),
                retrieved_at=repeated_hour(30, fold=1),
                available_to_model_at=repeated_hour(45, fold=1),
            ),
            dict(
                first_published_at=early,
                last_updated_at=repeated_hour(45, fold=0),
                retrieved_at=repeated_hour(15, fold=1),
                available_to_model_at=repeated_hour(30, fold=1),
            ),
        )
        for original in source_records():
            for values in cases:
                with self.subTest(record=type(original).__name__, values=values):
                    record = replace(original, **values)
                    for field, supplied in values.items():
                        actual = getattr(record, field)
                        if supplied is None:
                            self.assertIsNone(actual)
                        else:
                            self.assertIs(actual.tzinfo, timezone.utc)
                            self.assertEqual(
                                actual, supplied.astimezone(timezone.utc)
                            )

    def test_event_without_retrieval_still_orders_available_and_update_instants(
        self,
    ) -> None:
        event = make_event("synthetic-dst-event", ("synthetic-dst-evidence",))
        first_pass = repeated_hour(45, fold=0)
        second_pass = repeated_hour(15, fold=1)
        for field in ("available_to_model_at", "last_updated_at"):
            values = dict(
                retrieved_at=None,
                first_published_at=second_pass,
                last_updated_at=None,
                available_to_model_at=repeated_hour(59, fold=1),
            )
            values[field] = first_pass
            with self.subTest(field=field):
                with self.assertRaisesRegex(ValueError, field):
                    replace(event, **values)
        valid = replace(
            event,
            retrieved_at=None,
            first_published_at=first_pass,
            last_updated_at=second_pass,
            available_to_model_at=second_pass,
        )
        self.assertIsNone(valid.retrieved_at)
        self.assertEqual(
            valid.available_to_model_at - valid.first_published_at,
            timedelta(minutes=30),
        )
        self.assertEqual(valid.last_updated_at, second_pass.astimezone(timezone.utc))

    def test_same_wall_time_with_different_fold_remains_distinct(self) -> None:
        for original in source_records():
            with self.subTest(record=type(original).__name__):
                record = replace(
                    original,
                    first_published_at=repeated_hour(0, fold=0),
                    last_updated_at=repeated_hour(30, fold=0),
                    retrieved_at=repeated_hour(30, fold=0),
                    available_to_model_at=repeated_hour(30, fold=1),
                )
                self.assertEqual(
                    record.available_to_model_at - record.retrieved_at,
                    timedelta(hours=1),
                )
                simultaneous = replace(
                    record, available_to_model_at=record.retrieved_at
                )
                self.assertNotEqual(
                    immutable_record_hash(record), immutable_record_hash(simultaneous)
                )

    def test_equal_and_equivalent_offset_instants_are_valid(self) -> None:
        instant = repeated_hour(30, fold=1).astimezone(timezone.utc)
        offset_instant = instant.astimezone(
            timezone(timedelta(hours=5, minutes=30))
        )
        for original in source_records():
            with self.subTest(record=type(original).__name__):
                record = replace(
                    original,
                    first_published_at=offset_instant,
                    last_updated_at=instant,
                    retrieved_at=offset_instant,
                    available_to_model_at=instant,
                )
                for field in (
                    "first_published_at", "last_updated_at", "retrieved_at",
                    "available_to_model_at",
                ):
                    self.assertEqual(getattr(record, field), instant)
                    self.assertIs(getattr(record, field).tzinfo, timezone.utc)
                all_utc = replace(
                    record, first_published_at=instant, retrieved_at=instant
                )
                self.assertEqual(
                    immutable_record_hash(record), immutable_record_hash(all_utc)
                )

    def test_optional_source_timestamps_preserve_none(self) -> None:
        for record in source_records():
            with self.subTest(record=type(record).__name__):
                self.assertIsNone(
                    replace(record, last_updated_at=None).last_updated_at
                )
        event = replace(
            source_records()[1], retrieved_at=None, last_updated_at=None
        )
        self.assertIsNone(event.retrieved_at)
        self.assertIsNone(event.last_updated_at)


class AnalysisDatetimeContractTests(unittest.TestCase):
    def test_repeated_hour_cannot_hide_cutoff_after_generation(self) -> None:
        for cutoff, generated in (
            (repeated_hour(15, fold=1), repeated_hour(45, fold=0)),
            (repeated_hour(30, fold=1), repeated_hour(30, fold=0)),
        ):
            for record in analysis_records():
                with self.subTest(
                    record=type(record).__name__, cutoff=cutoff, generated=generated
                ):
                    with self.assertRaisesRegex(ValueError, "information_cutoff"):
                        replace(
                            record, information_cutoff=cutoff, generated_at=generated
                        )

    def test_valid_analysis_can_cross_repeated_hour(self) -> None:
        cutoff = repeated_hour(45, fold=0)
        generated = repeated_hour(15, fold=1)
        for original in analysis_records():
            with self.subTest(record=type(original).__name__):
                record = replace(
                    original, information_cutoff=cutoff, generated_at=generated
                )
                self.assertEqual(
                    record.generated_at - record.information_cutoff,
                    timedelta(minutes=30),
                )
                self.assertEqual(
                    record.information_cutoff, cutoff.astimezone(timezone.utc)
                )
                self.assertEqual(
                    record.generated_at, generated.astimezone(timezone.utc)
                )
                self.assertIs(record.information_cutoff.tzinfo, timezone.utc)
                self.assertIs(record.generated_at.tzinfo, timezone.utc)

    def test_same_wall_time_with_different_fold_is_one_hour_apart(self) -> None:
        for original in analysis_records():
            with self.subTest(record=type(original).__name__):
                record = replace(
                    original,
                    information_cutoff=repeated_hour(30, fold=0),
                    generated_at=repeated_hour(30, fold=1),
                )
                self.assertEqual(
                    record.generated_at - record.information_cutoff,
                    timedelta(hours=1),
                )
                simultaneous = replace(
                    record, generated_at=record.information_cutoff
                )
                self.assertNotEqual(
                    immutable_record_hash(record), immutable_record_hash(simultaneous)
                )

    def test_equal_and_equivalent_offset_instants_are_valid(self) -> None:
        instant = repeated_hour(30, fold=1).astimezone(timezone.utc)
        offset_instant = instant.astimezone(timezone(timedelta(hours=-8)))
        for original in analysis_records():
            with self.subTest(record=type(original).__name__):
                record = replace(
                    original, information_cutoff=offset_instant, generated_at=instant
                )
                self.assertEqual(record.information_cutoff, record.generated_at)
                self.assertIs(record.information_cutoff.tzinfo, timezone.utc)
                self.assertIs(record.generated_at.tzinfo, timezone.utc)
                all_utc = replace(record, information_cutoff=instant)
                self.assertEqual(
                    immutable_record_hash(record), immutable_record_hash(all_utc)
                )


class DatetimeInputValidationTests(unittest.TestCase):
    def test_all_temporal_fields_reject_naive_and_wrong_typed_values(self) -> None:
        for record in (*source_records(), *analysis_records()):
            if hasattr(record, "first_published_at"):
                fields = (
                    "first_published_at", "last_updated_at", "retrieved_at",
                    "available_to_model_at",
                )
            else:
                fields = ("information_cutoff", "generated_at")
            for field in fields:
                for value in (
                    datetime(2026, 1, 1, 12), date(2026, 1, 1),
                    "2026-01-01T12:00:00Z", 0, True,
                ):
                    with self.subTest(
                        record=type(record).__name__, field=field, value=value
                    ):
                        with self.assertRaisesRegex(ValueError, field):
                            replace(record, **{field: value})

    def test_required_temporal_fields_reject_none(self) -> None:
        cases = (
            (
                source_records()[0],
                ("first_published_at", "retrieved_at", "available_to_model_at"),
            ),
            (source_records()[1], ("first_published_at", "available_to_model_at")),
            *(
                (record, ("information_cutoff", "generated_at"))
                for record in analysis_records()
            ),
        )
        for record, fields in cases:
            for field in fields:
                with self.subTest(record=type(record).__name__, field=field):
                    with self.assertRaisesRegex(ValueError, field):
                        replace(record, **{field: None})


if __name__ == "__main__":
    unittest.main()
