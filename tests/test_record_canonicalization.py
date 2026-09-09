from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from causal_investment_engine.repository import (
    ImmutableRecordConflict,
    SQLiteResearchRepository,
)
from causal_investment_engine.repository.serialization import immutable_record_hash

from factories import (
    make_edge,
    make_evidence,
    make_event,
    make_forecast,
    make_scenarios,
)


class RecordCanonicalizationTests(unittest.TestCase):
    def test_equivalent_numeric_inputs_have_one_hash(self) -> None:
        cases = (
            (
                make_event("event-1", ("evidence-1",)),
                dict(novelty_score=1, surprise_score=0, magnitude_score=0, confidence=1),
            ),
            (
                make_edge(),
                dict(
                    prior_probability=0,
                    posterior_probability=1,
                    strength_mean=-1,
                    strength_std=0,
                ),
            ),
            (make_scenarios()[0], dict(probability=1)),
            (
                make_forecast(),
                dict(scenario_probability=1, confidence=0, priced_in_estimate=1),
            ),
        )
        for base, values in cases:
            with self.subTest(record=type(base).__name__):
                integral = replace(base, **values)
                floating = replace(
                    base,
                    **{
                        name: -0.0 if value == 0 else float(value)
                        for name, value in values.items()
                    },
                )
                self.assertEqual(
                    immutable_record_hash(integral), immutable_record_hash(floating)
                )
                for name in values:
                    self.assertIs(type(getattr(integral, name)), float)

        integer_bounds = {
            name: (-1, 0)
            for name in (
                "revenue_delta_pct",
                "eps_delta_pct",
                "fair_value_delta_pct",
                "expected_return_pct",
            )
        }
        integral = replace(make_forecast(), **integer_bounds)
        floating = replace(
            make_forecast(), **{name: (-1.0, -0.0) for name in integer_bounds}
        )
        self.assertEqual(
            immutable_record_hash(integral), immutable_record_hash(floating)
        )
        for name in integer_bounds:
            self.assertTrue(
                all(type(value) is float for value in getattr(integral, name))
            )

    def test_numeric_records_are_idempotent_after_reopen(self) -> None:
        evidence = make_evidence("evidence-1")
        event = replace(
            make_event("event-1", (evidence.evidence_id,)),
            novelty_score=1,
            surprise_score=-0.0,
            magnitude_score=0,
            confidence=1,
        )
        edge = replace(
            make_edge(),
            prior_probability=0,
            posterior_probability=1,
            strength_mean=-1,
            strength_std=-0.0,
        )
        scenarios = (replace(make_scenarios()[0], probability=1),)
        forecast = replace(
            make_forecast(),
            scenario_probability=1,
            confidence=1,
            priced_in_estimate=-0.0,
            revenue_delta_pct=(-5, -1),
            eps_delta_pct=(-8, 0),
            fair_value_delta_pct=(-10, -0.0),
            expected_return_pct=(-8, 2),
        )
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "canonicalization.sqlite3"
            with SQLiteResearchRepository(database) as repo:
                repo.append_evidence(evidence)
                repo.append_event(event)
                repo.append_causal_edge(edge)
                repo.append_scenario_set(scenarios)
                repo.append_forecast(forecast)
            with SQLiteResearchRepository(database) as repo:
                pairs = (
                    (repo.append_event, event, repo.get_event(event.event_id)),
                    (repo.append_causal_edge, edge, repo.list_causal_edges()[0]),
                    (repo.append_forecast, forecast, repo.list_forecasts()[0]),
                )
                for append, original, reloaded in pairs:
                    with self.subTest(record=type(original).__name__):
                        self.assertEqual(
                            immutable_record_hash(original),
                            immutable_record_hash(reloaded),
                        )
                        self.assertFalse(append(original).inserted)
                        self.assertFalse(append(reloaded).inserted)
                reloaded_scenarios = repo.list_scenarios()
                for retry in (scenarios, reloaded_scenarios):
                    self.assertTrue(
                        all(not item.inserted for item in repo.append_scenario_set(retry))
                    )
                with self.assertRaises(ImmutableRecordConflict):
                    repo.append_event(replace(event, confidence=0.5))

    def test_hash_case_cannot_create_duplicate_evidence(self) -> None:
        lowercase = make_evidence("evidence-1")
        uppercase = replace(lowercase, content_hash=lowercase.content_hash.upper())
        self.assertEqual(uppercase.content_hash, lowercase.content_hash)
        self.assertEqual(
            immutable_record_hash(uppercase), immutable_record_hash(lowercase)
        )
        for original, alternate in ((lowercase, uppercase), (uppercase, lowercase)):
            with self.subTest(original=original.content_hash):
                with SQLiteResearchRepository() as repo:
                    self.assertTrue(repo.append_evidence(original).inserted)
                    self.assertFalse(repo.append_evidence(alternate).inserted)
                    result = repo.append_evidence(
                        replace(alternate, evidence_id="evidence-2")
                    )
                    self.assertFalse(result.inserted)
                    self.assertEqual(result.duplicate_of, original.evidence_id)
                    self.assertEqual(len(repo.list_evidence()), 1)
                    reloaded = repo.get_evidence(original.evidence_id)
                    self.assertFalse(repo.append_evidence(reloaded).inserted)
                    with self.assertRaises(ImmutableRecordConflict):
                        repo.append_evidence(
                            replace(
                                alternate,
                                evidence_id="evidence-3",
                                title="Different title",
                            )
                        )

    def test_existing_canonical_record_hashes_are_preserved(self) -> None:
        # Captured before canonicalization changed; ordinary float/lowercase
        # records must keep their existing immutable identities.
        cases = (
            (
                make_evidence("evidence-1"),
                "d3bc16fef05c3faab7761d2ab4006520a70b93c6ea040bf3eb0b4e6f9236cb5c",
            ),
            (
                make_event("event-1", ("evidence-1",)),
                "f2a5f7eeb0fadcdb3b3f9683ec503c6045b2eb7daee393e9a8758977f824ffa4",
            ),
            (
                make_edge(),
                "764bab3bb7d49cd34a5befbb0715df9f1b2bd3bb26f25685d97f2e5fac10e4fb",
            ),
            (
                make_scenarios()[0],
                "bb5b69ca86b834a04df51b1ccf4d3202bf4935116d3acf8f7d3b56580673a12c",
            ),
            (
                make_forecast(),
                "495f2d8c63f2eed7bef77bac409bd3746edd3ceecaeeff437dcd7a11d4f2c585",
            ),
        )
        for record, expected in cases:
            with self.subTest(record=type(record).__name__):
                self.assertEqual(immutable_record_hash(record), expected)


if __name__ == "__main__":
    unittest.main()
