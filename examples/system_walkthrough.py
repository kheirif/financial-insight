"""Reproducible integration walkthrough; all content and analytical values are fixtures.

Run after installing the package. JSON on stdout summarizes actual ledger reads
and checked rejections. No extraction, estimation, market data, or performance
evaluation is performed. The temporary SQLite database is reopened and verified.
"""

from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from causal_investment_engine import (
    ArticleFamilyService, ArticleRelationship, ArticleRelationType,
    CausalEdge, CompanyIRAdapter, Event, Forecast, Horizon,
    IngestionPolicyError, IngestionService, LicenseClass, NewsProviderAdapter,
    RegulatorGovernmentAdapter, Scenario,
    SECFilingAdapter, SourceDefinition, SourceTier, SourceType, SourceUse,
    SQLiteResearchRepository,
)
from causal_investment_engine.repository.errors import (
    ImmutableRecordConflict, PointInTimeIntegrityError, ReferentialIntegrityError,
)


START = datetime(2026, 1, 1, 9, tzinfo=timezone.utc)
MODEL = "synthetic-manual-fixture-v1"
SNAPSHOT = "synthetic-system-walkthrough-v3"


def check(condition: bool) -> None:
    """Keep integration checks and their evaluated operations active under -O."""
    if not condition:
        raise AssertionError("Synthetic system walkthrough check failed")


def at(hour: int) -> datetime:
    return START + timedelta(hours=hour)


def policy(
    source_id: str, source_type: SourceType, *, source_tier: SourceTier = SourceTier.PRIMARY,
) -> SourceDefinition:
    return SourceDefinition(
        source_id=source_id, source_version_id=f"{source_id}-v1",
        source_name=f"Synthetic {source_id} fixtures", source_type=source_type,
        source_tier=source_tier, is_primary=source_tier is SourceTier.PRIMARY,
        license_class=LicenseClass.SYNTHETIC,
        allowed_uses=(SourceUse.RAW_STORAGE, SourceUse.INTERNAL_RESEARCH),
        license_reference=f"{source_id}-fixture-policy-v1",
        redistribution_constraints="This synthetic policy prohibits redistribution.",
        cadence="event_driven", enabled=True, provider="synthetic-fixtures",
        active_from=START, retrieved_at=START, available_to_model_at=START,
    )


def run_walkthrough() -> dict[str, object]:
    checks: list[str] = []
    with TemporaryDirectory(prefix="financial-insight-demo-") as directory:
        database = Path(directory) / "research.sqlite3"
        with SQLiteResearchRepository(database) as repo:
            ir_policy = policy("synthetic-ir", SourceType.COMPANY_IR)
            sec_policy = policy("synthetic-sec", SourceType.SEC_FILING)
            regulator_policy = policy("synthetic-regulator", SourceType.REGULATOR)
            government_policy = policy("synthetic-government", SourceType.GOVERNMENT)
            news_policy = policy(
                "synthetic-news", SourceType.NEWS_PROVIDER, source_tier=SourceTier.HIGH_TRUST_NEWS,
            )
            copy_policy = policy(
                "synthetic-news-copy", SourceType.NEWS_PROVIDER, source_tier=SourceTier.AGGREGATOR,
            )
            sources = (ir_policy, sec_policy, regulator_policy, government_policy, news_policy, copy_policy)
            for source in sources:
                check(repo.append_source_definition(source).inserted)
            ingestion = IngestionService(repo)
            adapter = CompanyIRAdapter()
            # Explicit labels and summaries exercise storage; no extractor runs.
            updates = (
                ("report", "reported", None,
                 "Synthetic issuer reports a qualified packaging line with 100 units."),
                ("denial", "denied", "denial",
                 "Synthetic issuer denies that customer qualification is complete."),
                ("correction", "reported", "correction",
                 "Synthetic correction: 90 units are installed; qualification is pending."),
                ("confirmation", "confirmed", "confirmation",
                 "Synthetic issuer confirms customer qualification of the 90-unit line."),
            )
            envelopes = []
            events = []
            for index, (name, status, relation, content) in enumerate(updates, start=1):
                metadata: dict[str, object] = {
                    "source_id": ir_policy.source_id,
                    "source_version_id": ir_policy.source_version_id,
                    "issuer_id": "synthetic-chipco", "release_id": name,
                    "canonical_url": f"https://ir.example.test/releases/{name}",
                    "title": f"Synthetic capacity {name}", "evidence_status": status,
                    "first_published_at": at(index) - timedelta(minutes=2),
                    "retrieved_at": at(index) - timedelta(minutes=1),
                    "available_to_model_at": at(index),
                    "requested_uses": ["raw_storage", "internal_research"],
                    "metadata_json": (
                        '{"fixture":true,"labels":"manual",'
                        '"ontology_version":"synthetic-inline-ontology-v1",'
                        '"prompt_version":"not_applicable_no_llm"}'
                    ),
                }
                if envelopes:
                    metadata.update(
                        root_release_id="report",
                        parent_evidence_id=envelopes[-1].evidence_id,
                        lineage_relation=relation,
                    )
                envelope = adapter.to_envelope(content, metadata=metadata)
                check(ingestion.ingest(envelope).inserted)
                check(not ingestion.ingest(envelope).inserted)
                check(repo.get_ingestion_envelope(envelope.evidence_id) == envelope)
                event = Event(
                    event_id=f"event-{name}", title=envelope.title,
                    first_published_at=envelope.first_published_at,
                    retrieved_at=envelope.retrieved_at,
                    available_to_model_at=envelope.available_to_model_at,
                    source_name=ir_policy.source_name, source_tier=ir_policy.source_tier,
                    evidence_status=envelope.evidence_status,
                    event_type="capacity_qualification", summary=content,
                    entities=("SYNTHETIC_CHIPCO",), evidence_ids=(envelope.evidence_id,),
                    novelty_score=0.5, surprise_score=0.0, magnitude_score=0.5,
                    confidence=0.5, tags=("synthetic", "manual-label"),
                    parent_event_id=None if not events else events[-1].event_id,
                    lineage_relation=envelope.lineage_relation,
                )
                check(repo.append_event(event).inserted)
                envelopes.append(envelope)
                events.append(event)
            checks.append("IR ingestion, provenance round trips, and exact retries")

            original = envelopes[0]
            # Equal raw text demonstrates dependence across two supplied sources.
            filing = SECFilingAdapter().to_envelope(original.raw_content, metadata={
                "source_id": sec_policy.source_id,
                "source_version_id": sec_policy.source_version_id,
                "cik": 9999000001, "accession_number": "9999000002-26-000001",
                "primary_document": "synthetic-8k.htm", "form": "8-K",
                "title": "Synthetic copy in a filing", "evidence_status": "reported",
                "first_published_at": at(1),
                "retrieved_at": at(1) + timedelta(minutes=1),
                "available_to_model_at": at(1) + timedelta(minutes=2),
                "requested_uses": ["raw_storage", "internal_research"],
            })
            check(ingestion.ingest(filing).inserted)
            links = ArticleFamilyService(repo).record_exact_copies(
                (original.evidence_id, filing.evidence_id),
                observed_at=at(1) + timedelta(minutes=3),
                available_to_model_at=at(1) + timedelta(minutes=4),
            )
            check(len(links) == 1 and links[0].inserted)
            check(len(repo.list_article_families(
                as_of=at(1) + timedelta(minutes=3),
            )) == 2)
            check(len(repo.list_article_families(
                as_of=at(1) + timedelta(minutes=4),
            )) == 1)
            checks.append("SEC ingestion and model-visible exact-copy relationship")

            timeline = []
            for index in range(1, 5):
                visible = repo.list_events(as_of=at(index))
                check(tuple(visible) == tuple(events[:index]))
                check(repo.list_event_family(events[0].event_id, as_of=at(index)) == visible)
                if index < 4:
                    check(repo.get_evidence(envelopes[index].evidence_id, as_of=at(index)) is None)
                timeline.append({
                    "as_of": at(index).isoformat(),
                    "visible_event_ids": [event.event_id for event in visible],
                    "latest_status": visible[-1].evidence_status.value,
                    "latest_relation": (
                        None if visible[-1].lineage_relation is None
                        else visible[-1].lineage_relation.value
                    ),
                    "visible_evidence_count": len(repo.list_evidence(as_of=at(index))),
                })
            checks.append("Report, denial, correction, and confirmation remain distinct at each cutoff")

            try:
                repo.append_event(replace(
                    events[0], event_id="future-evidence-attempt",
                    evidence_ids=(envelopes[-1].evidence_id,),
                ))
            except PointInTimeIntegrityError:
                check(repo.get_event("future-evidence-attempt") is None)
            else:
                raise AssertionError("future evidence was accepted")
            checks.append("Future evidence rejected without persisting an event")

            try:
                ingestion.ingest(replace(original, raw_content="Changed immutable fixture"))
            except ImmutableRecordConflict:
                check(repo.get_ingestion_envelope(original.evidence_id) == original)
            else:
                raise AssertionError("changed content reused an immutable ID")
            checks.append("Conflicting immutable identifier rejected")

            try:
                ingestion.ingest(replace(
                    original, evidence_id="disallowed-use", document_family_id="disallowed-family",
                    requested_uses=(SourceUse.RAW_STORAGE, SourceUse.REDISTRIBUTION),
                ))
            except IngestionPolicyError:
                check(repo.get_evidence("disallowed-use") is None)
                check(repo.get_ingestion_envelope("disallowed-use") is None)
            else:
                raise AssertionError("a disallowed use was accepted")
            checks.append("Disallowed redistribution rejected before storage")

            cutoff = at(4)
            evidence_ids = tuple(item.evidence_id for item in envelopes)
            edge = CausalEdge(
                edge_id="synthetic-edge", event_id=events[-1].event_id,
                source_node="qualified_packaging_capacity", target_node="issuer_revenue",
                sign=1, lag_min_days=90, lag_max_days=730,
                prior_probability=0.5, posterior_probability=0.5,
                strength_mean=0.0, strength_std=0.1, evidence_ids=evidence_ids,
                falsifiers=("Qualified capacity fails to produce customer orders.",),
                mechanism="Synthetic hypothesis: qualified capacity may enable shipments if demand exists.",
                generated_at=cutoff + timedelta(minutes=1), information_cutoff=cutoff,
                model_version=MODEL, data_snapshot_id=SNAPSHOT,
            )
            check(repo.append_causal_edge(edge).inserted)
            # Horizon-specific values are chosen fixtures, never model estimates.
            configurations = (
                (Horizon.MARKET_1D_5D, (0.50, 0.20, 0.30), ((-1, 1), (1, 3), (-3, -1))),
                (Horizon.TACTICAL_1W_12W, (0.45, 0.25, 0.30), ((-2, 2), (2, 6), (-6, -2))),
                (Horizon.FUNDAMENTAL_1Q_8Q, (0.60, 0.25, 0.15), ((-3, 5), (5, 12), (-10, -3))),
                (Horizon.STRUCTURAL_2Y_5Y, (0.40, 0.35, 0.25), ((-5, 10), (10, 25), (-20, -5))),
            )
            expected_scenarios = []
            expected_forecasts = []
            for horizon, probabilities, ranges in configurations:
                scenarios = tuple(Scenario(
                    scenario_id=f"scenario-{horizon.value}-{name}",
                    scenario_set_id=f"set-{horizon.value}", event_id=events[-1].event_id,
                    horizon=horizon, name=name, probability=probabilities[ordinal], ordinal=ordinal,
                    generated_at=cutoff + timedelta(minutes=2), information_cutoff=cutoff,
                    assumptions=(f"Synthetic manual {name} assumptions for {horizon.value}; not calibrated.",),
                    evidence_ids=evidence_ids, model_version=MODEL, data_snapshot_id=SNAPSHOT,
                ) for ordinal, name in enumerate(("base", "expansion", "delay")))
                repo.append_scenario_set(scenarios)
                expected_scenarios.extend(scenarios)
                for scenario, bounds in zip(scenarios, ranges, strict=True):
                    forecast = Forecast(
                        forecast_id=f"forecast-{horizon.value}-{scenario.name}",
                        event_id=events[-1].event_id, scenario_id=scenario.scenario_id,
                        ticker="SYNTHETIC_CHIPCO", horizon=horizon,
                        generated_at=cutoff + timedelta(minutes=3), information_cutoff=cutoff,
                        scenario_name=scenario.name, scenario_probability=scenario.probability,
                        revenue_delta_pct=(0, 0), eps_delta_pct=(0, 0), fair_value_delta_pct=(0, 0),
                        expected_return_pct=bounds, confidence=0.5, priced_in_estimate=0.5,
                        evidence_ids=evidence_ids,
                        monitoring_triggers=("Synthetic customer orders", "Synthetic shipment volume"),
                        model_version=MODEL, data_snapshot_id=SNAPSHOT,
                    )
                    check(repo.append_forecast(forecast).inserted)
                    check(not repo.append_forecast(forecast).inserted)
                    expected_forecasts.append(forecast)
            check(repo.list_causal_edges(as_of=cutoff) == ())
            check(repo.list_scenarios(as_of=cutoff + timedelta(minutes=1)) == ())
            check(repo.list_forecasts(as_of=cutoff + timedelta(minutes=2)) == ())
            forecasts = repo.list_forecasts(as_of=cutoff + timedelta(minutes=3))
            check(len(forecasts) == 12)
            check({item.forecast_id: item for item in forecasts} == {
                item.forecast_id: item for item in expected_forecasts
            })
            checks.append("Four separate horizon scenario sets and 12 forecast round trips/retries")
            checks.append("Analytical outputs hidden until their generation timestamps")

            try:
                repo.append_forecast(replace(
                    forecasts[0], forecast_id="wrong-horizon",
                    horizon=(
                        Horizon.MARKET_1D_5D
                        if forecasts[0].horizon != Horizon.MARKET_1D_5D
                        else Horizon.STRUCTURAL_2Y_5Y
                    ),
                ))
            except ReferentialIntegrityError:
                check(len(repo.list_forecasts()) == 12)
            else:
                raise AssertionError("a forecast used a mismatched scenario horizon")
            checks.append("Forecast/scenario horizon mismatch rejected")

            # Later notices and statistical vintages cannot enter the 13:00 snapshot.
            public_envelopes = []
            public_document_replay = []
            public_cases = (
                (regulator_policy, "notice", "packaging-notice", "packaging-correction", 5,
                 ("2026-02-01", "2025-12-31")),
                (government_policy, "statistical_release", "capacity-2025-12", "capacity-2025-12", 7,
                 (None, None)),
            )
            for source, kind, document_id, revision_id, hour, effective_dates in public_cases:
                public_adapter = RegulatorGovernmentAdapter(source_type=source.source_type)
                versions = []
                for ordinal, current_id in enumerate((document_id, revision_id)):
                    available = at(hour + ordinal)
                    same_document_revision = ordinal == 1 and revision_id == document_id
                    metadata = {
                        "source_id": source.source_id,
                        "source_version_id": source.source_version_id,
                        "authority_id": f"{source.source_type.value}-authority",
                        "jurisdiction": "synthetic-jurisdiction",
                        "document_id": current_id, "document_type": kind,
                        "canonical_url": f"https://authority.example.test/{current_id}",
                        "title": f"Synthetic {kind} observation {ordinal + 1}",
                        "evidence_status": "reported",
                        "first_published_at": (
                            at(hour) if same_document_revision else available
                        ) - timedelta(minutes=2),
                        "retrieved_at": available - timedelta(minutes=1),
                        "available_to_model_at": available,
                        "requested_uses": ["raw_storage", "internal_research"],
                        "effective_date": effective_dates[ordinal],
                        "metadata_json": json.dumps({
                            "fixture": True,
                            "reference_period": "2025-12" if kind == "statistical_release" else None,
                        }),
                    }
                    if versions:
                        metadata.update(
                            document_version=2 if same_document_revision else 1,
                            root_document_id=document_id,
                            parent_evidence_id=versions[0].evidence_id,
                            lineage_relation="correction",
                            last_updated_at=(available - timedelta(minutes=2)) if same_document_revision else None,
                        )
                    envelope = public_adapter.to_envelope(
                        f"Synthetic {kind}: declared packaging units {100 - ordinal * 10}.",
                        metadata=metadata,
                    )
                    check(ingestion.ingest(envelope).inserted)
                    check(not ingestion.ingest(envelope).inserted)
                    check(repo.get_ingestion_envelope(envelope.evidence_id) == envelope)
                    check(repo.get_evidence(envelope.evidence_id, as_of=cutoff) is None)
                    versions.append(envelope)
                    public_envelopes.append(envelope)
                    # Emit provenance reconstructed from the accepted input.
                    accepted = repo.get_ingestion_envelope(envelope.evidence_id)
                    public_document_replay.append({
                        "evidence_id": accepted.evidence_id,
                        "source_version_id": accepted.source_version_id,
                        "available_to_model_at": accepted.available_to_model_at.isoformat(),
                        "declaration": json.loads(accepted.metadata_json)["regulator_government"],
                    })
                check(repo.get_evidence(
                    versions[1].evidence_id, as_of=versions[0].available_to_model_at,
                ) is None)
                check(len(repo.list_evidence(
                    document_family_id=versions[0].document_family_id,
                    as_of=versions[1].available_to_model_at,
                )) == 2)
            checks.append("Regulator and government originals/revisions retain dates, provenance, and exact retries")
            # The corrected notice claims a past effective date, but was learned later.
            try:
                repo.append_forecast(replace(
                    forecasts[0], forecast_id="retroactive-notice-attempt",
                    evidence_ids=(public_envelopes[1].evidence_id,),
                ))
            except PointInTimeIntegrityError:
                check(repo.list_forecasts() == forecasts)
            else:
                raise AssertionError("retroactive effective date leaked later knowledge into a forecast")
            for row in timeline:
                historical_cutoff = datetime.fromisoformat(row["as_of"])
                check([item.event_id for item in repo.list_events(as_of=historical_cutoff)] == row["visible_event_ids"])
                check(len(repo.list_evidence(as_of=historical_cutoff)) == row["visible_evidence_count"])
            check(repo.list_forecasts(as_of=cutoff + timedelta(minutes=3)) == forecasts)
            checks.append("Effective dates and later statistical revisions cannot rewrite earlier replay or forecasts")

            news_adapter = NewsProviderAdapter()
            news_envelopes = []
            news_cases = (
                (news_policy, "synthetic-wire", "packaging-report", 9,
                 "Synthetic wire reports packaging capacity of 100 units."),
                (copy_policy, "synthetic-republisher", "packaging-copy", 10,
                 "Synthetic republisher repeats a wire report of 100 packaging units."),
                (news_policy, "synthetic-wire", "packaging-report", 11,
                 "Synthetic wire corrects reported packaging capacity to 90 units."),
                (copy_policy, "synthetic-republisher", "attribution-note", 12,
                 "Synthetic provider declares packaging-copy was derived from packaging-report."),
            )
            for index, (source, publisher, story_id, hour, content) in enumerate(news_cases):
                metadata = {
                    "source_id": source.source_id,
                    "source_version_id": source.source_version_id,
                    "provider_id": "synthetic-news-feed", "publisher_id": publisher,
                    "story_id": story_id, "title": f"Synthetic {story_id}",
                    "evidence_status": "reported",
                    "first_published_at": at(9 if index == 2 else hour) - timedelta(minutes=2),
                    "retrieved_at": at(hour) - timedelta(minutes=1),
                    "available_to_model_at": at(hour),
                    "requested_uses": ["raw_storage", "internal_research"],
                    # This is a provider declaration, not an article relationship.
                    "metadata_json": json.dumps({
                        "fixture": True,
                        "declared_origin": "synthetic-wire:packaging-report" if index in (1, 3) else None,
                    }),
                }
                if index == 2:
                    metadata.update(
                        document_version=2, parent_evidence_id=news_envelopes[0].evidence_id,
                        lineage_relation="correction", last_updated_at=at(hour) - timedelta(minutes=2),
                    )
                envelope = news_adapter.to_envelope(content, metadata=metadata)
                check(ingestion.ingest(envelope).inserted)
                check(not ingestion.ingest(envelope).inserted)
                check(repo.get_ingestion_envelope(envelope.evidence_id) == envelope)
                check(envelope.canonical_url is None and envelope.provider_record_id is not None)
                check(repo.get_evidence(envelope.evidence_id, as_of=cutoff) is None)
                news_envelopes.append(envelope)
            check(repo.get_evidence(
                news_envelopes[2].evidence_id, as_of=news_envelopes[0].available_to_model_at,
            ) is None)
            check(repo.get_ingestion_envelope(news_envelopes[0].evidence_id) == news_envelopes[0])
            check(len(repo.list_article_relationships()) == 1)  # Existing SEC/IR exact copy only.
            families_before_syndication = repo.list_article_families(as_of=at(12))
            check(len(families_before_syndication) == 12)
            checks.append("Provider-only news ingestion preserves versions without inferring relationships or corroboration")

            syndication = ArticleRelationship(
                relationship_id="synthetic-news-syndication",
                evidence_id=news_envelopes[1].evidence_id,
                related_evidence_id=news_envelopes[0].evidence_id,
                relation_type=ArticleRelationType.DECLARED_SYNDICATION,
                basis_evidence_id=news_envelopes[3].evidence_id,
                observed_at=at(12), available_to_model_at=at(13),
                method="explicit-synthetic-provider-declaration", method_version="1",
            )
            check(repo.append_article_relationship(syndication).inserted)
            check(not repo.append_article_relationship(syndication).inserted)
            check(repo.list_article_families(as_of=at(12)) == families_before_syndication)
            for envelope in news_envelopes:
                check(repo.get_evidence(envelope.evidence_id).evidence_status == envelope.evidence_status)
            for row in timeline:
                check(len(repo.list_evidence(as_of=datetime.fromisoformat(row["as_of"]))) == row["visible_evidence_count"])
            check(repo.list_forecasts(as_of=cutoff + timedelta(minutes=3)) == forecasts)
            checks.append("Explicit evidence-backed syndication appears only at its own availability and leaves claim status unchanged")

            # Separate SQL connection deliberately exercises database mutation guards.
            with sqlite3.connect(database) as connection:
                try:
                    connection.execute("UPDATE evidence_records SET title = 'mutated'")
                except sqlite3.IntegrityError:
                    pass
                else:
                    raise AssertionError("audit evidence was mutable")
            check(repo.get_evidence(original.evidence_id).title == original.title)
            checks.append("Direct SQL evidence mutation rejected")
            persisted_evidence = repo.list_evidence()
            persisted_events = repo.list_events()
            persisted_scenarios = repo.list_scenarios()
            check({item.scenario_id: item for item in persisted_scenarios} == {
                item.scenario_id: item for item in expected_scenarios
            })

        with SQLiteResearchRepository(database) as reopened:
            check(reopened.list_evidence() == persisted_evidence)
            check(reopened.list_events() == persisted_events)
            persisted_edges = reopened.list_causal_edges()
            check(persisted_edges == (edge,))
            check(reopened.list_scenarios() == persisted_scenarios)
            check(reopened.list_forecasts() == forecasts)
            persisted_sources = tuple(
                reopened.get_source_definition(source.source_id, as_of=at(13))
                for source in sources
            )
            check(persisted_sources == sources)
            for envelope in (*envelopes, filing, *public_envelopes, *news_envelopes):
                check(reopened.get_ingestion_envelope(envelope.evidence_id) == envelope)
            families = reopened.list_article_families(as_of=at(13))
            check(sorted(len(family.evidence_ids) for family in families) == [1] * 9 + [2, 2])
            check(reopened.get_article_relationship(syndication.relationship_id) == syndication)
            checks.append("Evidence, provenance, events, edge, scenarios, forecasts, and families survive reopen")

    return {
        "fixture_only": True,
        "ledger_as_of": at(13).isoformat(),
        "analytical_values": "Hand-authored synthetic inputs; no extraction, causal estimation, or investment performance measured.",
        "provenance": {
            "model_version": MODEL, "data_snapshot_id": SNAPSHOT,
            "information_cutoff": at(4).isoformat(),
            "prompt_version": "not_applicable_no_llm",
            "ontology_version": "synthetic-inline-ontology-v1 (declared by this fixture)",
        },
        "counts": {
            "sources": len(persisted_sources), "evidence": len(persisted_evidence),
            "events": len(persisted_events), "article_families": len(families),
            "causal_hypotheses": len(persisted_edges),
            "scenario_sets": len({item.scenario_set_id for item in persisted_scenarios}),
            "scenarios": len(persisted_scenarios), "forecasts": len(forecasts),
        },
        "checks_passed": checks,
        "timeline": timeline,
        "public_document_replay": public_document_replay,
        "news_replay": [{
            "evidence_id": item.evidence_id,
            "source_version_id": item.source_version_id,
            "provider_record_id": item.provider_record_id,
            "canonical_url": item.canonical_url,
            "available_to_model_at": item.available_to_model_at.isoformat(),
            "evidence_status": item.evidence_status.value,
        } for item in news_envelopes],
        "news_syndication": asdict(syndication),
        "evidence": [{
            "evidence_id": item.evidence_id,
            "parent_evidence_id": item.parent_evidence_id,
            "content_hash": item.content_hash,
            "first_published_at": item.first_published_at.isoformat(),
            "last_updated_at": None if item.last_updated_at is None else item.last_updated_at.isoformat(),
            "retrieved_at": item.retrieved_at.isoformat(),
            "available_to_model_at": item.available_to_model_at.isoformat(),
        } for item in persisted_evidence],
        "forecasts": [asdict(item) for item in forecasts],
    }


if __name__ == "__main__":
    print(json.dumps(run_walkthrough(), indent=2, default=lambda value: value.isoformat()))
