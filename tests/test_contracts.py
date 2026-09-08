import unittest
from dataclasses import replace
from datetime import timedelta

from causal_investment_engine.contracts import (
    CausalEdge,
    EvidenceRecord,
    EvidenceStatus,
    LineageRelation,
    assert_scenario_probabilities_sum_to_one,
)

from factories import make_edge, make_evidence, make_event, make_scenarios, timestamp


class EvidenceContractTests(unittest.TestCase):
    def test_rejects_incorrect_content_hash(self) -> None:
        base = make_evidence("evidence-1")
        with self.assertRaisesRegex(ValueError, "content_hash"):
            EvidenceRecord(
                evidence_id=base.evidence_id,
                document_family_id=base.document_family_id,
                source_name=base.source_name,
                source_tier=base.source_tier,
                evidence_status=base.evidence_status,
                title=base.title,
                raw_content=base.raw_content,
                content_hash="0" * 64,
                first_published_at=base.first_published_at,
                retrieved_at=base.retrieved_at,
                available_to_model_at=base.available_to_model_at,
            )

    def test_denial_requires_parent_and_denial_relation(self) -> None:
        with self.assertRaisesRegex(ValueError, "denied evidence"):
            make_evidence("denial", status=EvidenceStatus.DENIED)

    def test_available_time_cannot_precede_retrieval(self) -> None:
        base = make_evidence("evidence-1")
        with self.assertRaisesRegex(ValueError, "available_to_model_at"):
            replace(
                base,
                available_to_model_at=base.retrieved_at - timedelta(seconds=1),
            )

    def test_valid_denial_evidence_contract(self) -> None:
        record = make_evidence(
            "evidence-denial",
            family_id="family-denial",
            status=EvidenceStatus.DENIED,
            parent_evidence_id="evidence-report",
            relation=LineageRelation.DENIAL,
        )
        self.assertEqual(record.lineage_relation, LineageRelation.DENIAL)


class EventContractTests(unittest.TestCase):
    def test_rejects_information_available_before_retrieval(self) -> None:
        event = make_event("event-1", ("evidence-1",), available_at=timestamp(1, 13))
        assert event.retrieved_at is not None
        with self.assertRaisesRegex(ValueError, "available_to_model_at"):
            replace(
                event,
                available_to_model_at=event.retrieved_at - timedelta(seconds=1),
            )

    def test_denied_event_requires_lineage(self) -> None:
        with self.assertRaisesRegex(ValueError, "denied events"):
            make_event(
                "event-denied",
                ("evidence-denied",),
                status=EvidenceStatus.DENIED,
            )


class AnalysisContractTests(unittest.TestCase):
    def test_edge_requires_falsifier(self) -> None:
        edge = make_edge()
        with self.assertRaisesRegex(ValueError, "falsifiers"):
            replace(edge, falsifiers=())

    def test_scenario_probabilities_must_sum_to_one(self) -> None:
        scenarios = list(make_scenarios())
        scenarios[-1] = replace(scenarios[-1], probability=0.1)
        with self.assertRaisesRegex(ValueError, "sum to 1"):
            assert_scenario_probabilities_sum_to_one(scenarios)

    def test_scenario_ordinals_must_be_contiguous(self) -> None:
        scenarios = list(make_scenarios())
        scenarios[-1] = replace(scenarios[-1], ordinal=4)
        with self.assertRaisesRegex(ValueError, "ordinals"):
            assert_scenario_probabilities_sum_to_one(scenarios)


if __name__ == "__main__":
    unittest.main()
