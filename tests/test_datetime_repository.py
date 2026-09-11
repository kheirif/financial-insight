from __future__ import annotations

from contextlib import closing
from dataclasses import fields, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import tempfile
import unittest
from zoneinfo import ZoneInfo

from causal_investment_engine.contracts import (
    CausalEdge,
    EvidenceRecord,
    Event,
    Forecast,
    Scenario,
)
from causal_investment_engine.repository import SQLiteResearchRepository
from causal_investment_engine.repository.serialization import immutable_record_hash

from factories import (
    make_edge,
    make_evidence,
    make_event,
    make_forecast,
    make_scenarios,
)


ResearchRecord = EvidenceRecord | Event | CausalEdge | Scenario | Forecast
FoldRecords = tuple[EvidenceRecord, Event, CausalEdge, tuple[Scenario, ...], Forecast]


def repeated_hour(minute: int, *, fold: int) -> datetime:
    return datetime(
        2026, 11, 1, 1, minute, tzinfo=ZoneInfo("America/New_York"), fold=fold
    )


def append_seed(repo: SQLiteResearchRepository) -> None:
    # Earlier synthetic evidence keeps analytical references available in both
    # occurrences of the repeated hour.
    repo.append_evidence(make_evidence("evidence-1"))
    repo.append_event(make_event("event-1", ("evidence-1",)))


def fold_records() -> FoldRecords:
    evidence = replace(
        make_evidence("fold-evidence", family_id="fold-family"),
        first_published_at=repeated_hour(40, fold=0),
        last_updated_at=repeated_hour(50, fold=0),
        retrieved_at=repeated_hour(0, fold=1),
        available_to_model_at=repeated_hour(5, fold=1),
    )
    event = replace(
        make_event("fold-event", (evidence.evidence_id,)),
        first_published_at=repeated_hour(45, fold=0),
        last_updated_at=repeated_hour(55, fold=0),
        retrieved_at=repeated_hour(6, fold=1),
        available_to_model_at=repeated_hour(8, fold=1),
    )
    cutoff = repeated_hour(50, fold=0)
    edge = replace(
        make_edge(),
        information_cutoff=cutoff,
        generated_at=repeated_hour(10, fold=1),
    )
    scenarios = tuple(
        replace(
            scenario,
            information_cutoff=cutoff,
            generated_at=repeated_hour(20, fold=1),
        )
        for scenario in make_scenarios()
    )
    forecast = replace(
        make_forecast(),
        information_cutoff=cutoff,
        generated_at=repeated_hour(30, fold=1),
    )
    return evidence, event, edge, scenarios, forecast


def append_fold_records(repo: SQLiteResearchRepository, records: FoldRecords) -> None:
    evidence, event, edge, scenarios, forecast = records
    append_seed(repo)
    repo.append_evidence(evidence)
    repo.append_event(event)
    repo.append_causal_edge(edge)
    repo.append_scenario_set(scenarios)
    repo.append_forecast(forecast)


class DatetimeRepositoryTests(unittest.TestCase):
    def test_fold_crossing_records_keep_hashes_and_retries_after_reopen(self) -> None:
        records = fold_records()
        evidence, event, edge, scenarios, forecast = records
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "fold.sqlite3"
            with SQLiteResearchRepository(database) as repo:
                append_fold_records(repo, records)
            with SQLiteResearchRepository(database) as repo:
                pairs = (
                    (
                        repo.append_evidence,
                        evidence,
                        repo.get_evidence(evidence.evidence_id),
                    ),
                    (repo.append_event, event, repo.get_event(event.event_id)),
                    (repo.append_causal_edge, edge, repo.list_causal_edges()[0]),
                    (repo.append_forecast, forecast, repo.list_forecasts()[0]),
                )
                for append, original, reloaded in pairs:
                    with self.subTest(record=type(original).__name__):
                        self.assertEqual(original, reloaded)
                        self.assertEqual(
                            immutable_record_hash(original),
                            immutable_record_hash(reloaded),
                        )
                        self.assertFalse(append(original).inserted)
                        self.assertFalse(append(reloaded).inserted)
                reloaded_scenarios = repo.list_scenarios()
                self.assertEqual(scenarios, reloaded_scenarios)
                self.assertEqual(
                    tuple(map(immutable_record_hash, scenarios)),
                    tuple(map(immutable_record_hash, reloaded_scenarios)),
                )
                for retry in (scenarios, reloaded_scenarios):
                    self.assertTrue(
                        all(
                            not result.inserted
                            for result in repo.append_scenario_set(retry)
                        )
                    )
                self.assertEqual(repo.schema_version, repo.latest_supported_schema_version)
            # The existing storage format already represents UTC instants.
            with closing(sqlite3.connect(database)) as connection:
                stored = connection.execute(
                    "SELECT first_published_at, retrieved_at, available_to_model_at, "
                    "record_hash FROM evidence_records WHERE evidence_id = ?",
                    (evidence.evidence_id,),
                ).fetchone()
                self.assertEqual(
                    stored,
                    (
                        "2026-11-01T05:40:00.000000+00:00",
                        "2026-11-01T06:00:00.000000+00:00",
                        "2026-11-01T06:05:00.000000+00:00",
                        immutable_record_hash(evidence),
                    ),
                )

    def test_as_of_distinguishes_both_occurrences_of_the_local_hour(self) -> None:
        records = fold_records()
        evidence, event, edge, scenarios, forecast = records
        with SQLiteResearchRepository() as repo:
            append_fold_records(repo, records)
            queries = (
                (
                    lambda t: repo.get_evidence(evidence.evidence_id, as_of=t),
                    5,
                    evidence,
                ),
                (lambda t: repo.get_event(event.event_id, as_of=t), 8, event),
                (lambda t: repo.list_causal_edges(as_of=t), 10, (edge,)),
                (lambda t: repo.list_scenarios(as_of=t), 20, scenarios),
                (lambda t: repo.list_forecasts(as_of=t), 30, (forecast,)),
            )
            for query, minute, expected in queries:
                with self.subTest(record=type(expected).__name__, minute=minute):
                    # A later first-pass clock reading still precedes these records.
                    self.assertFalse(query(repeated_hour(59, fold=0)))
                    self.assertFalse(query(repeated_hour(minute, fold=0)))
                    instant = repeated_hour(minute, fold=1)
                    self.assertFalse(
                        query(
                            instant.astimezone(timezone.utc)
                            - timedelta(microseconds=1)
                        )
                    )
                    self.assertEqual(query(instant), expected)
                    self.assertEqual(
                        query(instant.astimezone(timezone.utc)), expected
                    )

    def test_different_folds_cannot_share_one_scenario_context(self) -> None:
        for field in ("generated_at", "information_cutoff"):
            with self.subTest(field=field), SQLiteResearchRepository() as repo:
                append_seed(repo)
                context = {
                    "information_cutoff": repeated_hour(0, fold=0),
                    "generated_at": repeated_hour(50, fold=1),
                }
                if field == "generated_at":
                    context[field] = repeated_hour(30, fold=0)
                valid = tuple(
                    replace(scenario, **context) for scenario in make_scenarios()
                )
                alternate = repeated_hour(
                    30 if field == "generated_at" else 0, fold=1
                )
                invalid = (
                    valid[0], replace(valid[1], **{field: alternate}), valid[2]
                )
                with self.assertRaisesRegex(ValueError, "same context"):
                    repo.append_scenario_set(invalid)
                self.assertEqual(repo.list_scenarios(), ())
                self.assertTrue(
                    all(result.inserted for result in repo.append_scenario_set(valid))
                )

    def test_equivalent_local_and_utc_scenario_contexts_are_accepted(self) -> None:
        for fold in (0, 1):
            with self.subTest(fold=fold), SQLiteResearchRepository() as repo:
                append_seed(repo)
                generated = repeated_hour(20, fold=fold)
                cutoff = repeated_hour(10, fold=fold)
                scenarios = tuple(
                    replace(
                        scenario,
                        generated_at=(
                            generated
                            if index == 0
                            else generated.astimezone(timezone.utc)
                        ),
                        information_cutoff=(
                            cutoff if index == 0 else cutoff.astimezone(timezone.utc)
                        ),
                    )
                    for index, scenario in enumerate(make_scenarios())
                )
                self.assertTrue(
                    all(
                        result.inserted
                        for result in repo.append_scenario_set(scenarios)
                    )
                )
                self.assertEqual(repo.list_scenarios(), scenarios)
                self.assertTrue(
                    all(
                        not result.inserted
                        for result in repo.append_scenario_set(scenarios)
                    )
                )

    def test_invalid_fold_evidence_and_event_timelines_never_reach_storage(self) -> None:
        with SQLiteResearchRepository() as repo:
            for base, append, listing in (
                (
                    make_evidence("invalid-evidence"),
                    repo.append_evidence,
                    repo.list_evidence,
                ),
                (
                    make_event("invalid-event", ("evidence-1",)),
                    repo.append_event,
                    repo.list_events,
                ),
            ):
                with self.subTest(record=type(base).__name__):
                    with self.assertRaisesRegex(ValueError, "available_to_model_at"):
                        append(
                            replace(
                                base,
                                retrieved_at=repeated_hour(15, fold=1),
                                available_to_model_at=repeated_hour(45, fold=0),
                            )
                        )
                    self.assertEqual(listing(), ())

    def test_invalid_fold_analysis_cutoffs_never_reach_storage(self) -> None:
        with SQLiteResearchRepository() as repo:
            append_seed(repo)
            for base, append, listing in (
                (make_edge(), repo.append_causal_edge, repo.list_causal_edges),
                (
                    replace(make_scenarios()[0], probability=1.0),
                    lambda scenario: repo.append_scenario_set((scenario,)),
                    repo.list_scenarios,
                ),
                (make_forecast(), repo.append_forecast, repo.list_forecasts),
            ):
                with self.subTest(record=type(base).__name__):
                    with self.assertRaisesRegex(ValueError, "information_cutoff"):
                        append(
                            replace(
                                base,
                                information_cutoff=repeated_hour(15, fold=1),
                                generated_at=repeated_hour(45, fold=0),
                            )
                        )
                    self.assertEqual(listing(), ())

    def test_stored_utc_records_accept_equivalent_local_timestamp_retries(self) -> None:
        originals = (
            make_evidence("evidence-1"),
            make_event("event-1", ("evidence-1",)),
            make_edge(),
            make_scenarios(),
            make_forecast(),
        )
        local_zone = ZoneInfo("America/New_York")

        def local_record(record: ResearchRecord) -> ResearchRecord:
            return replace(
                record,
                **{
                    field.name: getattr(record, field.name).astimezone(local_zone)
                    for field in fields(record)
                    if isinstance(getattr(record, field.name), datetime)
                },
            )

        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "existing-utc.sqlite3"
            with SQLiteResearchRepository(database) as repo:
                repo.append_evidence(originals[0])
                repo.append_event(originals[1])
                repo.append_causal_edge(originals[2])
                repo.append_scenario_set(originals[3])
                repo.append_forecast(originals[4])
            with SQLiteResearchRepository(database) as repo:
                for append, original in (
                    (repo.append_evidence, originals[0]),
                    (repo.append_event, originals[1]),
                    (repo.append_causal_edge, originals[2]),
                    (repo.append_forecast, originals[4]),
                ):
                    with self.subTest(record=type(original).__name__):
                        alternate = local_record(original)
                        self.assertEqual(
                            immutable_record_hash(original),
                            immutable_record_hash(alternate),
                        )
                        self.assertFalse(append(alternate).inserted)
                self.assertTrue(
                    all(
                        not result.inserted
                        for result in repo.append_scenario_set(
                            tuple(map(local_record, originals[3]))
                        )
                    )
                )


if __name__ == "__main__":
    unittest.main()
