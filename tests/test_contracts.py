import unittest
from dataclasses import replace
from datetime import datetime, timedelta

from causal_investment_engine import (
    CausalEdge,
    EvidenceLink,
    EvidenceRelation,
    Forecast,
    Scenario,
    ScenarioSet,
)
from tests.factories import BASE, evidence


class ContractTests(unittest.TestCase):
    def test_evidence_hash_is_deterministic(self) -> None:
        first = evidence()
        second = evidence()
        self.assertEqual(first.content_sha256, second.content_sha256)

    def test_hash_changes_when_body_changes(self) -> None:
        self.assertNotEqual(
            evidence().content_sha256,
            evidence(body="Different factual claim.").content_sha256,
        )

    def test_naive_datetime_rejected(self) -> None:
        record = evidence()
        with self.assertRaises(ValueError):
            replace(record, retrieved_at=datetime(2026, 1, 2, 14, 2))

    def test_timestamp_order_rejected(self) -> None:
        record = evidence()
        with self.assertRaises(ValueError):
            replace(
                record,
                retrieved_at=BASE - timedelta(minutes=1),
                available_to_model_at=BASE + timedelta(minutes=3),
            )

    def test_bad_supplied_hash_rejected(self) -> None:
        with self.assertRaises(ValueError):
            replace(evidence(), content_sha256="0" * 64)

    def test_self_link_rejected(self) -> None:
        item = evidence()
        with self.assertRaises(ValueError):
            EvidenceLink(
                source_evidence_id=item.evidence_id,
                target_evidence_id=item.evidence_id,
                relation=EvidenceRelation.CORRECTS,
                rationale="invalid",
                created_at=BASE,
            )

    def test_causal_edge_requires_falsifier(self) -> None:
        item = evidence()
        with self.assertRaises(ValueError):
            CausalEdge(
                source_node="event",
                target_node="revenue",
                mechanism="channel",
                sign=-1,
                lag_min_days=1,
                lag_max_days=30,
                prior_probability=0.4,
                posterior_probability=0.5,
                as_of=BASE + timedelta(hours=1),
                evidence_ids=(item.evidence_id,),
                falsifiers=(),
            )

    def test_causal_edge_probability_bounds(self) -> None:
        item = evidence()
        with self.assertRaises(ValueError):
            CausalEdge(
                source_node="event",
                target_node="revenue",
                mechanism="channel",
                sign=-1,
                lag_min_days=1,
                lag_max_days=30,
                prior_probability=1.2,
                posterior_probability=0.5,
                as_of=BASE + timedelta(hours=1),
                evidence_ids=(item.evidence_id,),
                falsifiers=("No qualification occurs",),
            )

    def test_scenarios_must_sum_to_one(self) -> None:
        item = evidence()
        with self.assertRaises(ValueError):
            ScenarioSet(
                subject="NVDA",
                as_of=BASE,
                scenarios=(
                    Scenario("base", 0.7, (), -0.1),
                    Scenario("upside", 0.4, (), 0.2),
                ),
                evidence_ids=(item.evidence_id,),
            )

    def test_forecast_requires_positive_horizon(self) -> None:
        item = evidence()
        with self.assertRaises(ValueError):
            Forecast(
                subject="NVDA",
                target_metric="revenue",
                horizon_days=0,
                expected_change=-0.1,
                confidence=0.5,
                generated_at=BASE,
                as_of=BASE,
                evidence_ids=(item.evidence_id,),
            )


if __name__ == "__main__":
    unittest.main()
