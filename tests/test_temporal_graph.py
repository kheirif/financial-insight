from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta, timezone
import unittest
from zoneinfo import ZoneInfo

from causal_investment_engine import CausalEdge, EntityDefinition, EntityType, Horizon
from causal_investment_engine.graph import TemporalGraphSnapshot, validate_temporal_graph


T = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)


def snapshot(**changes):
    values = dict(
        snapshot_id="graph-1", assembly_id="assembly-1", edge_ids=("edge-1",),
        entity_version_ids=("capacity-v1", "revenue-v1"), review_ids=(),
        evidence_ids=("evidence-1",), horizon=Horizon.FUNDAMENTAL_1Q_8Q,
        information_cutoff=T, generated_at=T + timedelta(minutes=1),
        available_to_model_at=T + timedelta(minutes=2), method_version="synthetic-guide-v1",
        model_version="not_applicable_no_model", prompt_version="not_applicable_no_prompt",
        ontology_version="synthetic-v1", data_snapshot_id="synthetic-fixture-v1",
    )
    values.update(changes)
    return TemporalGraphSnapshot(**values)


def entity(node, *, driver=False, **changes):
    values = dict(
        entity_id=node, entity_version_id=f"{node}-v1",
        entity_type=EntityType.FINANCIAL_DRIVER if driver else EntityType.TECHNOLOGY,
        canonical_name=f"Synthetic {node}", aliases=(), ontology_version="synthetic-v1",
        evidence_ids=("evidence-1",), observed_at=T, available_to_model_at=T, enabled=True,
    )
    values.update(changes)
    return EntityDefinition(**values)


def edge(source, target, *, lag=0, **changes):
    values = dict(
        edge_id=f"{source}-to-{target}", event_id="event-1", source_node=source,
        target_node=target, sign=1, lag_min_days=lag, lag_max_days=max(lag, 10),
        prior_probability=0.4, posterior_probability=0.5, strength_mean=0.2,
        strength_std=0.1, evidence_ids=("evidence-1",),
        falsifiers=("Synthetic operating capacity does not change.",),
        mechanism="A supplied synthetic hypothesis connecting declared nodes.",
        information_cutoff=T, generated_at=T, model_version="synthetic-guide-v1",
        data_snapshot_id="synthetic-fixture-v1",
    )
    values.update(changes)
    return CausalEdge(**values)


class TemporalGraphSnapshotTests(unittest.TestCase):
    def test_snapshot_is_frozen_and_tuple_order_is_canonical(self):
        record = snapshot(edge_ids=("z", "a"), entity_version_ids=("z", "a"),
                          review_ids=("z", "a"), evidence_ids=("z", "a"))
        for name in ("edge_ids", "entity_version_ids", "review_ids", "evidence_ids"):
            self.assertEqual(getattr(record, name), ("a", "z"))
        self.assertEqual(record, snapshot(edge_ids=("a", "z"), entity_version_ids=("a", "z"),
                                          review_ids=("a", "z"), evidence_ids=("a", "z")))
        with self.assertRaises(FrozenInstanceError):
            record.snapshot_id = "new-id"

    def test_identifiers_and_provenance_require_nonblank_utf8_text(self):
        for name in ("snapshot_id", "assembly_id", "method_version", "model_version",
                     "prompt_version", "ontology_version", "data_snapshot_id"):
            for value in ("", " \n", 1, True, None, "\ud800"):
                with self.subTest(name=name, value=repr(value)), self.assertRaises(ValueError):
                    snapshot(**{name: value})
        self.assertEqual(snapshot(method_version="  e\u0301\r\n🧪  ").method_version,
                         "  e\u0301\r\n🧪  ")

    def test_reference_collections_are_tuples_of_unique_nonblank_utf8_ids(self):
        for name in ("edge_ids", "entity_version_ids", "review_ids", "evidence_ids"):
            for value in ([], ["a"], None, "a", ("a", "a"), (1,), (" ",), ("\ud800",)):
                with self.subTest(name=name, value=repr(value)), self.assertRaises(ValueError):
                    snapshot(**{name: value})
        for name in ("edge_ids", "entity_version_ids", "evidence_ids"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                snapshot(**{name: ()})
        self.assertEqual(snapshot(review_ids=()).review_ids, ())

    def test_each_horizon_requires_explicit_enum(self):
        for horizon in Horizon:
            self.assertIs(snapshot(horizon=horizon).horizon, horizon)
        for value in ("fundamental_1q_8q", None, 1):
            with self.subTest(value=value), self.assertRaises(ValueError):
                snapshot(horizon=value)

    def test_times_require_aware_datetimes_and_ordered_instants(self):
        for name in ("information_cutoff", "generated_at", "available_to_model_at"):
            for value in (T.replace(tzinfo=None), None, "2026-01-01T12:00:00Z", 1):
                with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                    snapshot(**{name: value})
        for changes in ({"generated_at": T - timedelta(microseconds=1)},
                        {"available_to_model_at": T},
                        {"information_cutoff": T + timedelta(minutes=2)}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                snapshot(**changes)
        self.assertEqual(snapshot(generated_at=T, available_to_model_at=T).generated_at, T)

    def test_timestamps_normalize_offsets_to_utc(self):
        local = T.astimezone(timezone(timedelta(hours=5, minutes=30)))
        record = snapshot(information_cutoff=local, generated_at=local,
                          available_to_model_at=local)
        for name in ("information_cutoff", "generated_at", "available_to_model_at"):
            self.assertEqual(getattr(record, name), T)
            self.assertIs(getattr(record, name).tzinfo, timezone.utc)

    def test_timestamp_order_respects_repeated_daylight_saving_hour(self):
        zone = ZoneInfo("America/New_York")
        first = datetime(2026, 11, 1, 1, 45, tzinfo=zone, fold=0)
        later = datetime(2026, 11, 1, 1, 15, tzinfo=zone, fold=1)
        record = snapshot(information_cutoff=first, generated_at=later,
                          available_to_model_at=later)
        self.assertEqual(record.generated_at - record.information_cutoff, timedelta(minutes=30))
        self.assertIs(record.generated_at.tzinfo, timezone.utc)
        with self.assertRaises(ValueError):
            snapshot(information_cutoff=later, generated_at=first, available_to_model_at=later)
        with self.assertRaises(ValueError):
            snapshot(information_cutoff=first, generated_at=later, available_to_model_at=first)


class TemporalGraphValidationTests(unittest.TestCase):
    def test_valid_dag_accepts_parallel_hypotheses_without_changing_edges(self):
        first = edge("capacity", "revenue")
        edges = (first, replace(first, edge_id="alternate", sign=-1))
        definitions = (entity("capacity"), entity("revenue", driver=True))
        self.assertIsNone(validate_temporal_graph(edges, definitions))
        self.assertEqual(edges[0].posterior_probability, 0.5)
        self.assertEqual(edges[1].sign, -1)

    def test_graph_inputs_must_be_nonempty_typed_tuples(self):
        edges = (edge("a", "driver"),)
        definitions = (entity("a"), entity("driver", driver=True))
        for invalid in ((), [], list(edges), None, (None,), ("edge",)):
            with self.subTest(edges=invalid), self.assertRaises(ValueError):
                validate_temporal_graph(invalid, definitions)
        for invalid in ((), [], list(definitions), None, (None,), ("entity",)):
            with self.subTest(entities=invalid), self.assertRaises(ValueError):
                validate_temporal_graph(edges, invalid)

    def test_graph_rejects_duplicate_edge_and_entity_version_ids(self):
        first = edge("a", "driver")
        a, driver = entity("a"), entity("driver", driver=True)
        with self.assertRaisesRegex(ValueError, "edge IDs must be unique"):
            validate_temporal_graph((first, first), (a, driver))
        with self.assertRaisesRegex(ValueError, "entity version IDs must be unique"):
            validate_temporal_graph((first,), (a, a, driver))
        with self.assertRaisesRegex(ValueError, "entity version IDs must be unique"):
            validate_temporal_graph((first,), (a, replace(driver, entity_version_id=a.entity_version_id)))

    def test_each_stable_entity_pins_one_enabled_version(self):
        a = entity("a")
        driver = entity("driver", driver=True)
        with self.assertRaisesRegex(ValueError, "exactly one entity version"):
            validate_temporal_graph((edge("a", "driver"),),
                                    (a, replace(a, entity_version_id="a-v2"), driver))
        with self.assertRaisesRegex(ValueError, "must be enabled: a-v1"):
            validate_temporal_graph((edge("a", "driver"),),
                                    (replace(a, enabled=False), driver))

    def test_edge_endpoints_use_exact_stable_entity_ids(self):
        definitions = (entity("a"), entity("driver", driver=True))
        with self.assertRaisesRegex(ValueError, "missing entity definitions.*a-v1"):
            validate_temporal_graph((edge("a-v1", "driver"),), definitions)
        with self.assertRaisesRegex(ValueError, "missing entity definitions.*missing"):
            validate_temporal_graph((edge("missing", "driver"),), definitions)
        with self.assertRaisesRegex(ValueError, "unused entity definitions.*unused"):
            validate_temporal_graph((edge("a", "driver"),), definitions + (entity("unused"),))

    def test_lag_boundaries_are_strict_nonnegative_integers(self):
        original = edge("a", "driver")
        definitions = (entity("a"), entity("driver", driver=True))
        for name in ("lag_min_days", "lag_max_days"):
            for invalid in (False, True, 0.0, 1.5, float("nan"), float("inf"), "1", None, -1):
                # Also defend the graph boundary against a malformed legacy edge
                # reconstructed outside the current dataclass constructor.
                corrupted = replace(original)
                object.__setattr__(corrupted, name, invalid)
                with self.subTest(name=name, value=invalid), self.assertRaisesRegex(
                    ValueError, name
                ):
                    validate_temporal_graph((corrupted,), definitions)
        corrupted = replace(original, lag_min_days=2)
        object.__setattr__(corrupted, "lag_max_days", 1)
        with self.assertRaisesRegex(ValueError, "invalid lag interval"):
            validate_temporal_graph((corrupted,), definitions)
        self.assertIsNone(validate_temporal_graph((replace(original, lag_max_days=0),), definitions))

    def test_zero_lag_cycle_is_rejected_even_with_driver_exit(self):
        edges = (edge("a", "b", lag_max_days=0), edge("b", "a", lag_max_days=0),
                 edge("b", "driver"))
        with self.assertRaisesRegex(ValueError, "contemporaneous cycle"):
            validate_temporal_graph(edges, (entity("a"), entity("b"), entity("driver", driver=True)))

    def test_lag_ranges_including_zero_are_contemporaneous(self):
        edges = (edge("a", "b", lag_max_days=100), edge("b", "c", lag_max_days=30),
                 edge("c", "a", lag_max_days=1), edge("c", "driver", lag=20))
        with self.assertRaisesRegex(ValueError, "contemporaneous cycle"):
            validate_temporal_graph(edges, (entity("a"), entity("b"), entity("c"),
                                             entity("driver", driver=True)))

    def test_strictly_lagged_edge_breaks_cycle_with_a_driver_path(self):
        edges = (edge("a", "b"), edge("b", "c"), edge("c", "a", lag=1),
                 edge("c", "driver", lag=20))
        definitions = (entity("a"), entity("b"), entity("c"), entity("driver", driver=True))
        self.assertIsNone(validate_temporal_graph(edges, definitions))
        self.assertIsNone(validate_temporal_graph(tuple(reversed(edges)), tuple(reversed(definitions))))

    def test_positive_lag_elsewhere_does_not_excuse_contemporaneous_subcycle(self):
        edges = (edge("a", "b"), edge("b", "a"), edge("b", "c", lag=1),
                 edge("c", "b", lag=1), edge("c", "driver"))
        with self.assertRaisesRegex(ValueError, "contemporaneous cycle"):
            validate_temporal_graph(edges, (entity("a"), entity("b"), entity("c"),
                                             entity("driver", driver=True)))

    def test_disconnected_component_needs_its_own_driver_path(self):
        definitions = (entity("a"), entity("b"), entity("c"), entity("driver", driver=True))
        edges = (edge("a", "driver"), edge("b", "c"))
        with self.assertRaisesRegex(ValueError, "lack a path.*financial driver"):
            validate_temporal_graph(edges, definitions)
        edges += (edge("c", "driver-2"),)
        self.assertIsNone(validate_temporal_graph(edges, definitions + (entity("driver-2", driver=True),)))

    def test_lagged_cycle_cannot_borrow_a_disconnected_driver(self):
        edges = (edge("a", "b", lag=1), edge("b", "a", lag=1), edge("c", "driver"))
        with self.assertRaisesRegex(ValueError, "lack a path.*financial driver"):
            validate_temporal_graph(edges, (entity("a"), entity("b"), entity("c"),
                                             entity("driver", driver=True)))

    def test_lagged_cycle_without_any_sink_still_requires_driver(self):
        edges = (edge("a", "b", lag=1), edge("b", "a", lag=1))
        with self.assertRaisesRegex(ValueError, "lack a path.*financial driver"):
            validate_temporal_graph(edges, (entity("a"), entity("b")))
        self.assertIsNone(validate_temporal_graph(edges, (entity("a"), entity("b", driver=True))))

    def test_branch_to_dead_end_is_rejected_even_with_another_driver_path(self):
        edges = (edge("a", "driver"), edge("a", "dead-end"))
        with self.assertRaisesRegex(ValueError, "every sink must be a financial driver"):
            validate_temporal_graph(edges, (entity("a"), entity("driver", driver=True),
                                             entity("dead-end")))

    def test_driver_origin_does_not_hide_a_downstream_dead_end(self):
        edges = (edge("driver", "a"), edge("a", "b"))
        with self.assertRaisesRegex(ValueError, "lack a path.*financial driver"):
            validate_temporal_graph(edges, (entity("driver", driver=True), entity("a"), entity("b")))

    def test_paths_may_continue_from_one_financial_driver_to_another(self):
        edges = (edge("a", "revenue"), edge("revenue", "margin"))
        self.assertIsNone(validate_temporal_graph(edges, (entity("a"), entity("revenue", driver=True),
                                                         entity("margin", driver=True))))

    def test_existing_self_loop_prohibition_is_preserved(self):
        for lag in (0, 1):
            with self.subTest(lag=lag), self.assertRaisesRegex(ValueError, "same node"):
                edge("a", "a", lag=lag)

    def test_deep_chain_and_lagged_cycle_use_iterative_traversals(self):
        # Exceeds the ordinary Python recursion limit in both traversal directions.
        count = 2500
        definitions = tuple(entity(f"n{i}") for i in range(count)) + (entity("driver", driver=True),)
        chain = tuple(edge(f"n{i}", f"n{i + 1}") for i in range(count - 1))
        chain += (edge(f"n{count - 1}", "driver"),)
        self.assertIsNone(validate_temporal_graph(chain, definitions))
        self.assertIsNone(validate_temporal_graph(chain + (edge(f"n{count - 1}", "n0", lag=1),),
                                                 definitions))
        with self.assertRaisesRegex(ValueError, "contemporaneous cycle"):
            validate_temporal_graph(chain + (edge(f"n{count - 1}", "n0"),), definitions)


if __name__ == "__main__":
    unittest.main()
