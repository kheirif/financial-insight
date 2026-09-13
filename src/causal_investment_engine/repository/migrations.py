from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import sqlite3


@dataclass(frozen=True, slots=True)
class Migration:
    version: int
    name: str
    statements: tuple[str, ...]


_BASE_STATEMENTS = (
    """
    CREATE TABLE evidence_records (
        evidence_id TEXT PRIMARY KEY,
        document_family_id TEXT NOT NULL,
        source_name TEXT NOT NULL,
        source_tier TEXT NOT NULL CHECK (source_tier IN (
            'primary', 'high_trust_news', 'specialist', 'aggregator', 'social'
        )),
        evidence_status TEXT NOT NULL CHECK (evidence_status IN (
            'rumor', 'reported', 'corroborated', 'confirmed', 'denied', 'superseded'
        )),
        title TEXT NOT NULL,
        raw_content TEXT NOT NULL,
        content_hash TEXT NOT NULL,
        first_published_at TEXT NOT NULL,
        last_updated_at TEXT,
        retrieved_at TEXT NOT NULL,
        available_to_model_at TEXT NOT NULL,
        canonical_url TEXT,
        provider_record_id TEXT,
        language TEXT NOT NULL,
        metadata_json TEXT NOT NULL,
        record_hash TEXT NOT NULL,
        inserted_at TEXT NOT NULL
    )
    """,
    """
    CREATE UNIQUE INDEX uq_evidence_family_content
        ON evidence_records(document_family_id, content_hash)
    """,
    """
    CREATE INDEX idx_evidence_available
        ON evidence_records(available_to_model_at, evidence_id)
    """,
    """
    CREATE INDEX idx_evidence_family_available
        ON evidence_records(document_family_id, available_to_model_at)
    """,
    """
    CREATE TABLE evidence_lineage (
        child_evidence_id TEXT PRIMARY KEY
            REFERENCES evidence_records(evidence_id) ON DELETE RESTRICT,
        parent_evidence_id TEXT NOT NULL
            REFERENCES evidence_records(evidence_id) ON DELETE RESTRICT,
        relation TEXT NOT NULL CHECK (relation IN (
            'update', 'correction', 'denial', 'confirmation', 'supersession',
            'refinement', 'translation', 'syndication'
        )),
        available_to_model_at TEXT NOT NULL,
        CHECK (child_evidence_id <> parent_evidence_id)
    )
    """,
    """
    CREATE INDEX idx_evidence_lineage_parent
        ON evidence_lineage(parent_evidence_id, available_to_model_at)
    """,
    """
    CREATE TABLE events (
        event_id TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        first_published_at TEXT NOT NULL,
        last_updated_at TEXT,
        retrieved_at TEXT,
        available_to_model_at TEXT NOT NULL,
        source_name TEXT NOT NULL,
        source_tier TEXT NOT NULL CHECK (source_tier IN (
            'primary', 'high_trust_news', 'specialist', 'aggregator', 'social'
        )),
        evidence_status TEXT NOT NULL CHECK (evidence_status IN (
            'rumor', 'reported', 'corroborated', 'confirmed', 'denied', 'superseded'
        )),
        event_type TEXT NOT NULL,
        summary TEXT NOT NULL,
        entities_json TEXT NOT NULL,
        novelty_score REAL NOT NULL CHECK (novelty_score BETWEEN 0 AND 1),
        surprise_score REAL NOT NULL CHECK (surprise_score BETWEEN -1 AND 1),
        magnitude_score REAL NOT NULL CHECK (magnitude_score BETWEEN 0 AND 1),
        confidence REAL NOT NULL CHECK (confidence BETWEEN 0 AND 1),
        tags_json TEXT NOT NULL,
        record_hash TEXT NOT NULL,
        inserted_at TEXT NOT NULL
    )
    """,
    """
    CREATE INDEX idx_events_available
        ON events(available_to_model_at, event_id)
    """,
    """
    CREATE TABLE event_evidence (
        event_id TEXT NOT NULL REFERENCES events(event_id) ON DELETE RESTRICT,
        evidence_id TEXT NOT NULL REFERENCES evidence_records(evidence_id) ON DELETE RESTRICT,
        ordinal INTEGER NOT NULL CHECK (ordinal >= 0),
        linked_at TEXT NOT NULL,
        PRIMARY KEY (event_id, evidence_id),
        UNIQUE (event_id, ordinal)
    )
    """,
    """
    CREATE INDEX idx_event_evidence_evidence
        ON event_evidence(evidence_id, event_id)
    """,
    """
    CREATE TABLE event_lineage (
        child_event_id TEXT PRIMARY KEY REFERENCES events(event_id) ON DELETE RESTRICT,
        parent_event_id TEXT NOT NULL REFERENCES events(event_id) ON DELETE RESTRICT,
        relation TEXT NOT NULL CHECK (relation IN (
            'update', 'correction', 'denial', 'confirmation', 'supersession',
            'refinement', 'translation', 'syndication'
        )),
        available_to_model_at TEXT NOT NULL,
        CHECK (child_event_id <> parent_event_id)
    )
    """,
    """
    CREATE INDEX idx_event_lineage_parent
        ON event_lineage(parent_event_id, available_to_model_at)
    """,
    """
    CREATE TABLE causal_edges (
        edge_id TEXT PRIMARY KEY,
        event_id TEXT NOT NULL REFERENCES events(event_id) ON DELETE RESTRICT,
        source_node TEXT NOT NULL,
        target_node TEXT NOT NULL,
        sign INTEGER NOT NULL CHECK (sign IN (-1, 0, 1)),
        lag_min_days INTEGER NOT NULL CHECK (lag_min_days >= 0),
        lag_max_days INTEGER NOT NULL CHECK (lag_max_days >= lag_min_days),
        prior_probability REAL NOT NULL CHECK (prior_probability BETWEEN 0 AND 1),
        posterior_probability REAL NOT NULL CHECK (posterior_probability BETWEEN 0 AND 1),
        strength_mean REAL NOT NULL,
        strength_std REAL NOT NULL CHECK (strength_std >= 0),
        falsifiers_json TEXT NOT NULL,
        mechanism TEXT NOT NULL,
        generated_at TEXT NOT NULL,
        information_cutoff TEXT NOT NULL,
        model_version TEXT NOT NULL,
        data_snapshot_id TEXT NOT NULL,
        record_hash TEXT NOT NULL,
        inserted_at TEXT NOT NULL
    )
    """,
    """
    CREATE INDEX idx_causal_edges_event_generated
        ON causal_edges(event_id, generated_at)
    """,
    """
    CREATE TABLE causal_edge_evidence (
        edge_id TEXT NOT NULL REFERENCES causal_edges(edge_id) ON DELETE RESTRICT,
        evidence_id TEXT NOT NULL REFERENCES evidence_records(evidence_id) ON DELETE RESTRICT,
        ordinal INTEGER NOT NULL CHECK (ordinal >= 0),
        PRIMARY KEY (edge_id, evidence_id),
        UNIQUE (edge_id, ordinal)
    )
    """,
    """
    CREATE TABLE scenarios (
        scenario_id TEXT PRIMARY KEY,
        scenario_set_id TEXT NOT NULL,
        event_id TEXT NOT NULL REFERENCES events(event_id) ON DELETE RESTRICT,
        horizon TEXT NOT NULL CHECK (horizon IN (
            'market_1d_5d', 'tactical_1w_12w', 'fundamental_1q_8q', 'structural_2y_5y'
        )),
        name TEXT NOT NULL,
        probability REAL NOT NULL CHECK (probability BETWEEN 0 AND 1),
        ordinal INTEGER NOT NULL CHECK (ordinal >= 0),
        generated_at TEXT NOT NULL,
        information_cutoff TEXT NOT NULL,
        assumptions_json TEXT NOT NULL,
        model_version TEXT NOT NULL,
        data_snapshot_id TEXT NOT NULL,
        record_hash TEXT NOT NULL,
        inserted_at TEXT NOT NULL,
        UNIQUE (scenario_set_id, name),
        UNIQUE (scenario_set_id, ordinal)
    )
    """,
    """
    CREATE INDEX idx_scenarios_event_generated
        ON scenarios(event_id, generated_at)
    """,
    """
    CREATE TABLE scenario_evidence (
        scenario_id TEXT NOT NULL REFERENCES scenarios(scenario_id) ON DELETE RESTRICT,
        evidence_id TEXT NOT NULL REFERENCES evidence_records(evidence_id) ON DELETE RESTRICT,
        ordinal INTEGER NOT NULL CHECK (ordinal >= 0),
        PRIMARY KEY (scenario_id, evidence_id),
        UNIQUE (scenario_id, ordinal)
    )
    """,
    """
    CREATE TABLE forecasts (
        forecast_id TEXT PRIMARY KEY,
        event_id TEXT NOT NULL REFERENCES events(event_id) ON DELETE RESTRICT,
        scenario_id TEXT NOT NULL REFERENCES scenarios(scenario_id) ON DELETE RESTRICT,
        ticker TEXT NOT NULL,
        horizon TEXT NOT NULL CHECK (horizon IN (
            'market_1d_5d', 'tactical_1w_12w', 'fundamental_1q_8q', 'structural_2y_5y'
        )),
        generated_at TEXT NOT NULL,
        information_cutoff TEXT NOT NULL,
        scenario_name TEXT NOT NULL,
        scenario_probability REAL NOT NULL CHECK (scenario_probability BETWEEN 0 AND 1),
        revenue_delta_low REAL NOT NULL,
        revenue_delta_high REAL NOT NULL,
        eps_delta_low REAL NOT NULL,
        eps_delta_high REAL NOT NULL,
        fair_value_delta_low REAL NOT NULL,
        fair_value_delta_high REAL NOT NULL,
        expected_return_low REAL NOT NULL,
        expected_return_high REAL NOT NULL,
        confidence REAL NOT NULL CHECK (confidence BETWEEN 0 AND 1),
        priced_in_estimate REAL NOT NULL CHECK (priced_in_estimate BETWEEN 0 AND 1),
        model_version TEXT NOT NULL,
        data_snapshot_id TEXT NOT NULL,
        record_hash TEXT NOT NULL,
        inserted_at TEXT NOT NULL
    )
    """,
    """
    CREATE INDEX idx_forecasts_event_generated
        ON forecasts(event_id, generated_at)
    """,
    """
    CREATE INDEX idx_forecasts_ticker_horizon_generated
        ON forecasts(ticker, horizon, generated_at)
    """,
    """
    CREATE TABLE forecast_evidence (
        forecast_id TEXT NOT NULL REFERENCES forecasts(forecast_id) ON DELETE RESTRICT,
        evidence_id TEXT NOT NULL REFERENCES evidence_records(evidence_id) ON DELETE RESTRICT,
        ordinal INTEGER NOT NULL CHECK (ordinal >= 0),
        PRIMARY KEY (forecast_id, evidence_id),
        UNIQUE (forecast_id, ordinal)
    )
    """,
    """
    CREATE TABLE forecast_monitoring_triggers (
        forecast_id TEXT NOT NULL REFERENCES forecasts(forecast_id) ON DELETE RESTRICT,
        ordinal INTEGER NOT NULL CHECK (ordinal >= 0),
        trigger_text TEXT NOT NULL,
        PRIMARY KEY (forecast_id, ordinal)
    )
    """,
)


_IMMUTABLE_TABLES = (
    "evidence_records",
    "evidence_lineage",
    "events",
    "event_evidence",
    "event_lineage",
    "causal_edges",
    "causal_edge_evidence",
    "scenarios",
    "scenario_evidence",
    "forecasts",
    "forecast_evidence",
    "forecast_monitoring_triggers",
)


def _immutable_triggers(table: str) -> tuple[str, str]:
    return (
        f"""
        CREATE TRIGGER {table}_reject_update
        BEFORE UPDATE ON {table}
        BEGIN
            SELECT RAISE(ABORT, '{table} is append-only');
        END
        """,
        f"""
        CREATE TRIGGER {table}_reject_delete
        BEFORE DELETE ON {table}
        BEGIN
            SELECT RAISE(ABORT, '{table} is append-only');
        END
        """,
    )


_SOURCE_REGISTRY_STATEMENTS = (
    """
    CREATE TABLE source_definitions (
        source_id TEXT NOT NULL,
        source_version_id TEXT NOT NULL PRIMARY KEY,
        source_name TEXT NOT NULL,
        source_tier TEXT NOT NULL CHECK (source_tier IN (
            'primary', 'high_trust_news', 'specialist', 'aggregator', 'social'
        )),
        source_type TEXT NOT NULL CHECK (source_type IN (
            'sec_filing', 'company_ir', 'regulator', 'government',
            'news_provider', 'specialist', 'aggregator', 'social'
        )),
        is_primary INTEGER NOT NULL CHECK (is_primary IN (0, 1)),
        license_class TEXT NOT NULL CHECK (license_class IN (
            'public_domain', 'open_license', 'licensed',
            'permission_required', 'synthetic'
        )),
        allowed_uses_json TEXT NOT NULL,
        license_reference TEXT NOT NULL,
        redistribution_constraints TEXT NOT NULL,
        cadence TEXT NOT NULL,
        active_from TEXT NOT NULL,
        retrieved_at TEXT NOT NULL,
        available_to_model_at TEXT NOT NULL,
        enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
        canonical_domain TEXT,
        provider TEXT,
        active_until TEXT,
        supersedes_source_version_id TEXT UNIQUE,
        record_hash TEXT NOT NULL,
        inserted_at TEXT NOT NULL,
        UNIQUE (source_id, source_version_id),
        FOREIGN KEY (source_id, supersedes_source_version_id)
            REFERENCES source_definitions(source_id, source_version_id)
            ON DELETE RESTRICT,
        CHECK (is_primary = (source_tier = 'primary')),
        CHECK (canonical_domain IS NOT NULL OR provider IS NOT NULL),
        CHECK (supersedes_source_version_id <> source_version_id),
        CHECK (available_to_model_at >= retrieved_at),
        CHECK (active_until IS NULL OR active_until > active_from)
    )
    """,
    """
    CREATE UNIQUE INDEX uq_source_definitions_root
        ON source_definitions(source_id)
        WHERE supersedes_source_version_id IS NULL
    """,
    """
    CREATE INDEX idx_source_definitions_available
        ON source_definitions(source_id, available_to_model_at)
    """,
    """
    CREATE TRIGGER source_definitions_reject_conflicting_insert
    BEFORE INSERT ON source_definitions
    WHEN EXISTS (
        SELECT 1 FROM source_definitions
        WHERE source_version_id = NEW.source_version_id
           OR (source_id = NEW.source_id
               AND supersedes_source_version_id IS NULL
               AND NEW.supersedes_source_version_id IS NULL)
           OR supersedes_source_version_id = NEW.supersedes_source_version_id
    )
    BEGIN
        SELECT RAISE(ABORT, 'source_definitions is append-only: conflicting insert');
    END
    """,
    """
    CREATE TRIGGER source_definitions_require_parent
    BEFORE INSERT ON source_definitions
    WHEN NEW.supersedes_source_version_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM source_definitions
        WHERE source_id = NEW.source_id
          AND source_version_id = NEW.supersedes_source_version_id
    )
    BEGIN
        SELECT RAISE(
            ABORT, 'source definition parent must already exist for the same source'
        );
    END
    """,
    """
    CREATE TRIGGER source_definitions_reject_parent_future
    BEFORE INSERT ON source_definitions
    WHEN EXISTS (
        SELECT 1 FROM source_definitions
        WHERE source_id = NEW.source_id
          AND source_version_id = NEW.supersedes_source_version_id
          AND (retrieved_at > NEW.retrieved_at
               OR available_to_model_at > NEW.available_to_model_at)
    )
    BEGIN
        SELECT RAISE(ABORT, 'source definition cannot precede its parent');
    END
    """,
) + _immutable_triggers("source_definitions")


_INGESTION_STATEMENTS = (
    """
    CREATE TABLE ingestion_records (
        requested_evidence_id TEXT NOT NULL PRIMARY KEY,
        canonical_evidence_id TEXT NOT NULL
            REFERENCES evidence_records(evidence_id) ON DELETE RESTRICT,
        source_id TEXT NOT NULL,
        source_version_id TEXT NOT NULL,
        adapter_name TEXT NOT NULL,
        adapter_version TEXT NOT NULL,
        requested_uses_json TEXT NOT NULL,
        envelope_hash TEXT NOT NULL,
        inserted_at TEXT NOT NULL,
        FOREIGN KEY (source_id, source_version_id)
            REFERENCES source_definitions(source_id, source_version_id)
            ON DELETE RESTRICT
    )
    """,
    """
    CREATE INDEX idx_ingestion_canonical_evidence
        ON ingestion_records(canonical_evidence_id)
    """,
    """
    CREATE INDEX idx_ingestion_source_version
        ON ingestion_records(source_id, source_version_id)
    """,
    """
    CREATE TRIGGER ingestion_records_reject_conflicting_insert
    BEFORE INSERT ON ingestion_records
    WHEN EXISTS (
        SELECT 1 FROM ingestion_records
        WHERE requested_evidence_id = NEW.requested_evidence_id
    )
    BEGIN
        SELECT RAISE(ABORT, 'ingestion_records is append-only: conflicting insert');
    END
    """,
    """
    CREATE TRIGGER ingestion_records_require_references
    BEFORE INSERT ON ingestion_records
    WHEN NOT EXISTS (
        SELECT 1 FROM evidence_records
        WHERE evidence_id = NEW.canonical_evidence_id
    ) OR NOT EXISTS (
        SELECT 1 FROM source_definitions
        WHERE source_id = NEW.source_id
          AND source_version_id = NEW.source_version_id
    )
    BEGIN
        SELECT RAISE(ABORT, 'ingestion evidence and source must already exist');
    END
    """,
    """
    CREATE TRIGGER ingestion_records_reject_alias_evidence_collision
    BEFORE INSERT ON ingestion_records
    WHEN NEW.requested_evidence_id <> NEW.canonical_evidence_id AND EXISTS (
        SELECT 1 FROM evidence_records
        WHERE evidence_id = NEW.requested_evidence_id
    )
    BEGIN
        SELECT RAISE(ABORT, 'ingestion alias cannot replace an evidence identifier');
    END
    """,
    """
    CREATE TRIGGER ingestion_records_require_canonical_provenance
    BEFORE INSERT ON ingestion_records
    WHEN NEW.requested_evidence_id <> NEW.canonical_evidence_id AND NOT EXISTS (
        SELECT 1 FROM ingestion_records
        WHERE requested_evidence_id = NEW.canonical_evidence_id
          AND canonical_evidence_id = NEW.canonical_evidence_id
          AND source_id = NEW.source_id
          AND source_version_id = NEW.source_version_id
          AND adapter_name = NEW.adapter_name
          AND adapter_version = NEW.adapter_version
          AND requested_uses_json = NEW.requested_uses_json
    )
    BEGIN
        SELECT RAISE(ABORT, 'ingestion alias requires matching canonical provenance');
    END
    """,
    """
    CREATE TRIGGER evidence_records_reject_conflicting_insert
    BEFORE INSERT ON evidence_records
    WHEN EXISTS (
        SELECT 1 FROM evidence_records
        WHERE evidence_id = NEW.evidence_id
           OR (document_family_id = NEW.document_family_id
               AND content_hash = NEW.content_hash)
    )
    BEGIN
        SELECT RAISE(ABORT, 'evidence_records is append-only: conflicting insert');
    END
    """,
    """
    CREATE TRIGGER evidence_records_reject_ingestion_alias
    BEFORE INSERT ON evidence_records
    WHEN EXISTS (
        SELECT 1 FROM ingestion_records
        WHERE requested_evidence_id = NEW.evidence_id
          AND requested_evidence_id <> canonical_evidence_id
    )
    BEGIN
        SELECT RAISE(ABORT, 'evidence identifier is reserved by an ingestion alias');
    END
    """,
    """
    CREATE TRIGGER evidence_lineage_reject_conflicting_insert
    BEFORE INSERT ON evidence_lineage
    WHEN EXISTS (
        SELECT 1 FROM evidence_lineage
        WHERE child_evidence_id = NEW.child_evidence_id
    ) OR EXISTS (
        SELECT 1 FROM ingestion_records
        WHERE canonical_evidence_id = NEW.child_evidence_id
    )
    BEGIN
        SELECT RAISE(ABORT, 'evidence_lineage is append-only: conflicting insert');
    END
    """,
) + _immutable_triggers("ingestion_records")


_ARTICLE_FAMILY_STATEMENTS = (
    """
    CREATE TABLE article_relationships (
        relationship_id TEXT NOT NULL PRIMARY KEY,
        evidence_id TEXT NOT NULL REFERENCES evidence_records(evidence_id)
            ON DELETE RESTRICT,
        related_evidence_id TEXT NOT NULL REFERENCES evidence_records(evidence_id)
            ON DELETE RESTRICT,
        relation_type TEXT NOT NULL CHECK (relation_type IN (
            'exact_copy', 'declared_syndication'
        )),
        observed_at TEXT NOT NULL,
        available_to_model_at TEXT NOT NULL,
        method TEXT NOT NULL,
        method_version TEXT NOT NULL,
        basis_evidence_id TEXT REFERENCES evidence_records(evidence_id)
            ON DELETE RESTRICT,
        record_hash TEXT NOT NULL,
        inserted_at TEXT NOT NULL,
        CHECK (evidence_id <> related_evidence_id),
        CHECK (relation_type <> 'exact_copy' OR evidence_id < related_evidence_id),
        CHECK (relation_type <> 'declared_syndication' OR basis_evidence_id IS NOT NULL),
        CHECK (available_to_model_at >= observed_at)
    )
    """,
    """
    CREATE TABLE article_relationship_retractions (
        retraction_id TEXT NOT NULL PRIMARY KEY,
        relationship_id TEXT NOT NULL UNIQUE
            REFERENCES article_relationships(relationship_id) ON DELETE RESTRICT,
        observed_at TEXT NOT NULL,
        available_to_model_at TEXT NOT NULL,
        reason TEXT NOT NULL,
        method TEXT NOT NULL,
        method_version TEXT NOT NULL,
        basis_evidence_id TEXT NOT NULL REFERENCES evidence_records(evidence_id)
            ON DELETE RESTRICT,
        record_hash TEXT NOT NULL,
        inserted_at TEXT NOT NULL,
        CHECK (available_to_model_at >= observed_at)
    )
    """,
    """
    CREATE INDEX idx_article_relationships_available
        ON article_relationships(available_to_model_at, relationship_id)
    """,
    """
    CREATE INDEX idx_article_retractions_available
        ON article_relationship_retractions(available_to_model_at, retraction_id)
    """,
    """
    CREATE TRIGGER article_relationships_reject_conflicting_insert
    BEFORE INSERT ON article_relationships
    WHEN EXISTS (
        SELECT 1 FROM article_relationships
        WHERE relationship_id = NEW.relationship_id
    )
    BEGIN
        SELECT RAISE(ABORT, 'article_relationships is append-only: conflicting insert');
    END
    """,
    """
    CREATE TRIGGER article_relationships_require_evidence
    BEFORE INSERT ON article_relationships
    WHEN NOT EXISTS (
        SELECT 1 FROM evidence_records WHERE evidence_id = NEW.evidence_id
    ) OR NOT EXISTS (
        SELECT 1 FROM evidence_records WHERE evidence_id = NEW.related_evidence_id
    ) OR (NEW.basis_evidence_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM evidence_records WHERE evidence_id = NEW.basis_evidence_id
    ))
    BEGIN
        SELECT RAISE(ABORT, 'article relationship evidence must already exist');
    END
    """,
    """
    CREATE TRIGGER article_relationships_reject_future_evidence
    BEFORE INSERT ON article_relationships
    WHEN EXISTS (
        SELECT 1 FROM evidence_records
        WHERE evidence_id IN (
            NEW.evidence_id, NEW.related_evidence_id, NEW.basis_evidence_id
        ) AND available_to_model_at > NEW.observed_at
    )
    BEGIN
        SELECT RAISE(ABORT, 'article relationship cannot precede its evidence');
    END
    """,
    """
    CREATE TRIGGER article_relationships_require_exact_content
    BEFORE INSERT ON article_relationships
    WHEN NEW.relation_type = 'exact_copy' AND EXISTS (
        SELECT 1 FROM evidence_records AS a, evidence_records AS b
        WHERE a.evidence_id = NEW.evidence_id
          AND b.evidence_id = NEW.related_evidence_id
          AND (a.content_hash <> b.content_hash
               OR CAST(a.raw_content AS BLOB) <> CAST(b.raw_content AS BLOB))
    )
    BEGIN
        SELECT RAISE(ABORT, 'exact_copy requires identical content and hashes');
    END
    """,
    """
    CREATE TRIGGER article_retractions_reject_conflicting_insert
    BEFORE INSERT ON article_relationship_retractions
    WHEN EXISTS (
        SELECT 1 FROM article_relationship_retractions
        WHERE retraction_id = NEW.retraction_id
           OR relationship_id = NEW.relationship_id
    )
    BEGIN
        SELECT RAISE(ABORT, 'article_relationship_retractions is append-only: conflicting insert');
    END
    """,
    """
    CREATE TRIGGER article_retractions_require_references
    BEFORE INSERT ON article_relationship_retractions
    WHEN NOT EXISTS (
        SELECT 1 FROM article_relationships WHERE relationship_id = NEW.relationship_id
    ) OR NOT EXISTS (
        SELECT 1 FROM evidence_records WHERE evidence_id = NEW.basis_evidence_id
    )
    BEGIN
        SELECT RAISE(ABORT, 'article retraction relationship and evidence must already exist');
    END
    """,
    """
    CREATE TRIGGER article_retractions_reject_future_references
    BEFORE INSERT ON article_relationship_retractions
    WHEN EXISTS (
        SELECT 1 FROM article_relationships
        WHERE relationship_id = NEW.relationship_id
          AND available_to_model_at > NEW.observed_at
    ) OR EXISTS (
        SELECT 1 FROM evidence_records
        WHERE evidence_id = NEW.basis_evidence_id
          AND available_to_model_at > NEW.observed_at
    )
    BEGIN
        SELECT RAISE(ABORT, 'article retraction cannot precede its relationship or evidence');
    END
    """,
) + _immutable_triggers("article_relationships") + _immutable_triggers(
    "article_relationship_retractions"
)


_STRUCTURED_CLAIM_STATEMENTS = (
    """
    CREATE TABLE structured_claims (
        claim_id TEXT PRIMARY KEY NOT NULL,
        claim_family_id TEXT NOT NULL,
        claim_type TEXT NOT NULL,
        statement TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN (
            'rumor', 'reported', 'corroborated', 'confirmed', 'denied', 'superseded'
        )),
        spans_json TEXT NOT NULL,
        information_cutoff TEXT NOT NULL,
        generated_at TEXT NOT NULL,
        available_to_model_at TEXT NOT NULL,
        extractor_version TEXT NOT NULL,
        model_version TEXT NOT NULL,
        prompt_version TEXT NOT NULL,
        ontology_version TEXT NOT NULL,
        data_snapshot_id TEXT NOT NULL,
        parent_claim_id TEXT REFERENCES structured_claims(claim_id) ON DELETE RESTRICT,
        lineage_relation TEXT CHECK (lineage_relation IN (
            'update', 'correction', 'denial', 'confirmation', 'supersession', 'refinement'
        )),
        record_hash TEXT NOT NULL,
        inserted_at TEXT NOT NULL,
        CHECK (length(CAST(claim_id AS BLOB)) > 0 AND length(CAST(claim_family_id AS BLOB)) > 0),
        CHECK (length(CAST(claim_type AS BLOB)) > 0 AND length(CAST(statement AS BLOB)) > 0),
        CHECK (length(CAST(extractor_version AS BLOB)) > 0 AND length(CAST(model_version AS BLOB)) > 0),
        CHECK (length(CAST(prompt_version AS BLOB)) > 0 AND length(CAST(ontology_version AS BLOB)) > 0),
        CHECK (length(CAST(data_snapshot_id AS BLOB)) > 0),
        CHECK (information_cutoff <= generated_at),
        CHECK (generated_at <= available_to_model_at),
        CHECK ((parent_claim_id IS NULL) = (lineage_relation IS NULL)),
        CHECK (parent_claim_id IS NULL OR claim_id <> parent_claim_id),
        CHECK ((status = 'denied') = (COALESCE(lineage_relation, '') = 'denial')),
        CHECK (COALESCE(lineage_relation, '') <> 'confirmation' OR status = 'confirmed'),
        CHECK (COALESCE(lineage_relation, '') <> 'supersession' OR status = 'superseded')
    )
    """,
    """
    CREATE UNIQUE INDEX uq_claim_family_root
        ON structured_claims(claim_family_id) WHERE parent_claim_id IS NULL
    """,
    """
    CREATE INDEX idx_claims_available
        ON structured_claims(available_to_model_at, generated_at, claim_id)
    """,
    """
    CREATE INDEX idx_claims_family_available
        ON structured_claims(claim_family_id, available_to_model_at, generated_at, claim_id)
    """,
    """
    CREATE INDEX idx_claims_parent ON structured_claims(parent_claim_id)
    """,
    """
    CREATE TRIGGER structured_claims_reject_conflicting_insert
    BEFORE INSERT ON structured_claims
    WHEN EXISTS (
        SELECT 1 FROM structured_claims
        WHERE claim_id = NEW.claim_id
           OR (NEW.parent_claim_id IS NULL AND parent_claim_id IS NULL
               AND claim_family_id = NEW.claim_family_id)
    )
    BEGIN
        SELECT RAISE(ABORT, 'structured_claims is append-only: conflicting insert');
    END
    """,
    """
    CREATE TRIGGER structured_claims_require_existing_parent
    BEFORE INSERT ON structured_claims
    WHEN NEW.parent_claim_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM structured_claims
        WHERE claim_id = NEW.parent_claim_id AND claim_family_id = NEW.claim_family_id
    )
    BEGIN
        SELECT RAISE(ABORT, 'claim parent must already exist in the same family');
    END
    """,
    """
    CREATE TRIGGER structured_claims_reject_future_parent
    BEFORE INSERT ON structured_claims
    WHEN EXISTS (
        SELECT 1 FROM structured_claims
        WHERE claim_id = NEW.parent_claim_id AND available_to_model_at > NEW.information_cutoff
    )
    BEGIN
        SELECT RAISE(ABORT, 'claim parent was unavailable at the information cutoff');
    END
    """,
) + _immutable_triggers("structured_claims")


_ENTITY_REGISTRY_STATEMENTS = (
    """
    CREATE TABLE entity_definitions (
        entity_id TEXT NOT NULL,
        entity_version_id TEXT PRIMARY KEY NOT NULL,
        entity_type TEXT NOT NULL CHECK (entity_type IN (
            'issuer', 'security', 'private_company', 'government', 'product',
            'technology', 'geography', 'financial_driver', 'policy'
        )),
        canonical_name TEXT NOT NULL,
        aliases_json TEXT NOT NULL,
        ontology_version TEXT NOT NULL,
        evidence_ids_json TEXT NOT NULL,
        observed_at TEXT NOT NULL,
        available_to_model_at TEXT NOT NULL,
        enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
        supersedes_entity_version_id TEXT
            REFERENCES entity_definitions(entity_version_id) ON DELETE RESTRICT,
        record_hash TEXT NOT NULL,
        inserted_at TEXT NOT NULL,
        CHECK (length(CAST(entity_id AS BLOB)) > 0),
        CHECK (length(CAST(entity_version_id AS BLOB)) > 0),
        CHECK (length(CAST(canonical_name AS BLOB)) > 0),
        CHECK (length(CAST(ontology_version AS BLOB)) > 0),
        CHECK (observed_at <= available_to_model_at),
        CHECK (supersedes_entity_version_id IS NULL
            OR entity_version_id <> supersedes_entity_version_id)
    )
    """,
    """
    CREATE UNIQUE INDEX uq_entity_root
        ON entity_definitions(entity_id) WHERE supersedes_entity_version_id IS NULL
    """,
    """
    CREATE UNIQUE INDEX uq_entity_successor
        ON entity_definitions(supersedes_entity_version_id)
    """,
    """
    CREATE INDEX idx_entities_available
        ON entity_definitions(available_to_model_at, entity_id)
    """,
    """
    CREATE INDEX idx_entity_history
        ON entity_definitions(entity_id, available_to_model_at)
    """,
    """
    CREATE TRIGGER entity_definitions_reject_conflicting_insert
    BEFORE INSERT ON entity_definitions
    WHEN EXISTS (
        SELECT 1 FROM entity_definitions
        WHERE entity_version_id = NEW.entity_version_id
           OR supersedes_entity_version_id = NEW.supersedes_entity_version_id
           OR (NEW.supersedes_entity_version_id IS NULL
               AND supersedes_entity_version_id IS NULL AND entity_id = NEW.entity_id)
    )
    BEGIN
        SELECT RAISE(ABORT, 'entity_definitions is append-only: conflicting insert');
    END
    """,
    """
    CREATE TRIGGER entity_definitions_require_existing_parent
    BEFORE INSERT ON entity_definitions
    WHEN NEW.supersedes_entity_version_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM entity_definitions
        WHERE entity_version_id = NEW.supersedes_entity_version_id
          AND entity_id = NEW.entity_id AND entity_type = NEW.entity_type
    )
    BEGIN
        SELECT RAISE(ABORT, 'entity parent must already exist with the same identity and type');
    END
    """,
    """
    CREATE TRIGGER entity_definitions_reject_reversed_knowledge_times
    BEFORE INSERT ON entity_definitions
    WHEN EXISTS (
        SELECT 1 FROM entity_definitions
        WHERE entity_version_id = NEW.supersedes_entity_version_id
          AND (observed_at > NEW.observed_at OR available_to_model_at > NEW.available_to_model_at)
    )
    BEGIN
        SELECT RAISE(ABORT, 'entity knowledge times cannot precede its parent');
    END
    """,
    """
    CREATE TABLE claim_mentions (
        mention_id TEXT PRIMARY KEY NOT NULL,
        claim_id TEXT NOT NULL REFERENCES structured_claims(claim_id) ON DELETE RESTRICT,
        evidence_id TEXT NOT NULL REFERENCES evidence_records(evidence_id) ON DELETE RESTRICT,
        span_start INTEGER NOT NULL CHECK (typeof(span_start) = 'integer' AND span_start >= 0),
        span_end INTEGER NOT NULL CHECK (typeof(span_end) = 'integer' AND span_end > span_start),
        quote TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('unresolved', 'ambiguous', 'resolved')),
        entity_version_ids_json TEXT NOT NULL,
        basis_evidence_ids_json TEXT NOT NULL,
        information_cutoff TEXT NOT NULL,
        generated_at TEXT NOT NULL,
        available_to_model_at TEXT NOT NULL,
        method TEXT NOT NULL,
        method_version TEXT NOT NULL,
        ontology_version TEXT NOT NULL,
        data_snapshot_id TEXT NOT NULL,
        supersedes_mention_id TEXT REFERENCES claim_mentions(mention_id) ON DELETE RESTRICT,
        record_hash TEXT NOT NULL,
        inserted_at TEXT NOT NULL,
        CHECK (length(CAST(mention_id AS BLOB)) > 0),
        CHECK (length(CAST(quote AS BLOB)) > 0),
        CHECK (length(CAST(method AS BLOB)) > 0 AND length(CAST(method_version AS BLOB)) > 0),
        CHECK (length(CAST(ontology_version AS BLOB)) > 0 AND length(CAST(data_snapshot_id AS BLOB)) > 0),
        CHECK (information_cutoff <= generated_at AND generated_at <= available_to_model_at),
        CHECK (supersedes_mention_id IS NULL OR mention_id <> supersedes_mention_id)
    )
    """,
    """
    CREATE UNIQUE INDEX uq_claim_mention_root
        ON claim_mentions(claim_id, evidence_id, span_start, span_end)
        WHERE supersedes_mention_id IS NULL
    """,
    """
    CREATE UNIQUE INDEX uq_claim_mention_successor ON claim_mentions(supersedes_mention_id)
    """,
    """
    CREATE INDEX idx_mentions_available
        ON claim_mentions(available_to_model_at, generated_at, mention_id)
    """,
    """
    CREATE INDEX idx_mentions_claim_available
        ON claim_mentions(claim_id, available_to_model_at, generated_at, mention_id)
    """,
    """
    CREATE TRIGGER claim_mentions_reject_conflicting_insert
    BEFORE INSERT ON claim_mentions
    WHEN EXISTS (
        SELECT 1 FROM claim_mentions
        WHERE mention_id = NEW.mention_id OR supersedes_mention_id = NEW.supersedes_mention_id
           OR (NEW.supersedes_mention_id IS NULL AND supersedes_mention_id IS NULL
               AND claim_id = NEW.claim_id AND evidence_id = NEW.evidence_id
               AND span_start = NEW.span_start AND span_end = NEW.span_end)
    )
    BEGIN
        SELECT RAISE(ABORT, 'claim_mentions is append-only: conflicting insert');
    END
    """,
    """
    CREATE TRIGGER claim_mentions_require_existing_claim_and_evidence
    BEFORE INSERT ON claim_mentions
    WHEN NOT EXISTS (SELECT 1 FROM structured_claims WHERE claim_id = NEW.claim_id)
      OR NOT EXISTS (SELECT 1 FROM evidence_records WHERE evidence_id = NEW.evidence_id)
    BEGIN
        SELECT RAISE(ABORT, 'mention claim and evidence must already exist');
    END
    """,
    """
    CREATE TRIGGER claim_mentions_require_existing_parent
    BEFORE INSERT ON claim_mentions
    WHEN NEW.supersedes_mention_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM claim_mentions
        WHERE mention_id = NEW.supersedes_mention_id AND claim_id = NEW.claim_id
          AND evidence_id = NEW.evidence_id AND span_start = NEW.span_start AND span_end = NEW.span_end
          AND CAST(quote AS BLOB) = CAST(NEW.quote AS BLOB)
    )
    BEGIN
        SELECT RAISE(ABORT, 'mention parent must already exist for the same claim and exact span');
    END
    """,
    """
    CREATE TRIGGER claim_mentions_reject_future_references
    BEFORE INSERT ON claim_mentions
    WHEN EXISTS (
        SELECT 1 FROM structured_claims WHERE claim_id = NEW.claim_id
          AND available_to_model_at > NEW.information_cutoff
    ) OR EXISTS (
        SELECT 1 FROM evidence_records WHERE evidence_id = NEW.evidence_id
          AND available_to_model_at > NEW.information_cutoff
    ) OR EXISTS (
        SELECT 1 FROM claim_mentions WHERE mention_id = NEW.supersedes_mention_id
          AND available_to_model_at > NEW.information_cutoff
    )
    BEGIN
        SELECT RAISE(ABORT, 'mention references were unavailable at the information cutoff');
    END
    """,
) + _immutable_triggers("entity_definitions") + _immutable_triggers("claim_mentions")


_REVIEW_EXTRACTION_STATEMENTS = (
    """
    CREATE TABLE research_reviews (
        review_id TEXT PRIMARY KEY NOT NULL,
        target_type TEXT NOT NULL CHECK (target_type IN ('claim', 'mention', 'causal_edge')),
        target_id TEXT NOT NULL,
        decision TEXT NOT NULL CHECK (decision IN ('accept', 'reject', 'abstain')),
        reviewer_id TEXT NOT NULL,
        role TEXT NOT NULL CHECK (role IN ('review', 'adjudication')),
        rationale TEXT NOT NULL,
        evidence_ids_json TEXT NOT NULL,
        information_cutoff TEXT NOT NULL,
        generated_at TEXT NOT NULL,
        available_to_model_at TEXT NOT NULL,
        method_version TEXT NOT NULL,
        model_version TEXT NOT NULL,
        prompt_version TEXT NOT NULL,
        ontology_version TEXT NOT NULL,
        data_snapshot_id TEXT NOT NULL,
        basis_review_ids_json TEXT NOT NULL,
        supersedes_review_id TEXT REFERENCES research_reviews(review_id) ON DELETE RESTRICT,
        record_hash TEXT NOT NULL,
        inserted_at TEXT NOT NULL,
        CHECK (length(CAST(review_id AS BLOB)) > 0 AND length(CAST(target_id AS BLOB)) > 0),
        CHECK (length(CAST(reviewer_id AS BLOB)) > 0 AND length(CAST(rationale AS BLOB)) > 0),
        CHECK (length(CAST(method_version AS BLOB)) > 0 AND length(CAST(model_version AS BLOB)) > 0),
        CHECK (length(CAST(prompt_version AS BLOB)) > 0 AND length(CAST(ontology_version AS BLOB)) > 0),
        CHECK (length(CAST(data_snapshot_id AS BLOB)) > 0),
        CHECK (information_cutoff <= generated_at AND generated_at <= available_to_model_at),
        CHECK (supersedes_review_id IS NULL OR review_id <> supersedes_review_id)
    )
    """,
    """
    CREATE UNIQUE INDEX uq_review_root
        ON research_reviews(target_type, target_id, reviewer_id, role)
        WHERE supersedes_review_id IS NULL
    """,
    """
    CREATE UNIQUE INDEX uq_review_successor ON research_reviews(supersedes_review_id)
    """,
    """
    CREATE INDEX idx_reviews_available
        ON research_reviews(available_to_model_at, generated_at, review_id)
    """,
    """
    CREATE INDEX idx_reviews_target_available
        ON research_reviews(target_type, target_id, available_to_model_at, generated_at, review_id)
    """,
    """
    CREATE TRIGGER research_reviews_reject_conflicting_insert
    BEFORE INSERT ON research_reviews
    WHEN EXISTS (
        SELECT 1 FROM research_reviews
        WHERE review_id = NEW.review_id OR supersedes_review_id = NEW.supersedes_review_id
           OR (NEW.supersedes_review_id IS NULL AND supersedes_review_id IS NULL
               AND target_type = NEW.target_type AND target_id = NEW.target_id
               AND reviewer_id = NEW.reviewer_id AND role = NEW.role)
    )
    BEGIN
        SELECT RAISE(ABORT, 'research_reviews is append-only: conflicting insert');
    END
    """,
    """
    CREATE TRIGGER research_reviews_require_existing_target
    BEFORE INSERT ON research_reviews
    WHEN (NEW.target_type = 'claim' AND NOT EXISTS (
        SELECT 1 FROM structured_claims WHERE claim_id = NEW.target_id
    )) OR (NEW.target_type = 'mention' AND NOT EXISTS (
        SELECT 1 FROM claim_mentions WHERE mention_id = NEW.target_id
    )) OR (NEW.target_type = 'causal_edge' AND NOT EXISTS (
        SELECT 1 FROM causal_edges WHERE edge_id = NEW.target_id
    ))
    BEGIN
        SELECT RAISE(ABORT, 'review target must already exist');
    END
    """,
    """
    CREATE TRIGGER research_reviews_require_existing_parent
    BEFORE INSERT ON research_reviews
    WHEN NEW.supersedes_review_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM research_reviews WHERE review_id = NEW.supersedes_review_id
          AND target_type = NEW.target_type AND target_id = NEW.target_id
          AND reviewer_id = NEW.reviewer_id AND role = NEW.role
    )
    BEGIN
        SELECT RAISE(ABORT, 'review parent must already exist for the same target, reviewer, and role');
    END
    """,
    """
    CREATE TRIGGER research_reviews_reject_future_references
    BEFORE INSERT ON research_reviews
    WHEN (NEW.target_type = 'claim' AND EXISTS (
        SELECT 1 FROM structured_claims WHERE claim_id = NEW.target_id
          AND available_to_model_at > NEW.information_cutoff
    )) OR (NEW.target_type = 'mention' AND EXISTS (
        SELECT 1 FROM claim_mentions WHERE mention_id = NEW.target_id
          AND available_to_model_at > NEW.information_cutoff
    )) OR (NEW.target_type = 'causal_edge' AND EXISTS (
        SELECT 1 FROM causal_edges WHERE edge_id = NEW.target_id
          AND generated_at > NEW.information_cutoff
    )) OR EXISTS (
        SELECT 1 FROM research_reviews WHERE review_id = NEW.supersedes_review_id
          AND available_to_model_at > NEW.information_cutoff
    )
    BEGIN
        SELECT RAISE(ABORT, 'review references were unavailable at the information cutoff');
    END
    """,
    """
    CREATE TABLE extraction_runs (
        run_id TEXT PRIMARY KEY NOT NULL,
        evidence_id TEXT NOT NULL REFERENCES evidence_records(evidence_id) ON DELETE RESTRICT,
        rules_evidence_id TEXT NOT NULL REFERENCES evidence_records(evidence_id) ON DELETE RESTRICT,
        rules_content_hash TEXT NOT NULL CHECK (
            length(rules_content_hash) = 64 AND rules_content_hash NOT GLOB '*[^0-9a-f]*'
        ),
        claim_ids_json TEXT NOT NULL,
        abstentions_json TEXT NOT NULL,
        information_cutoff TEXT NOT NULL,
        generated_at TEXT NOT NULL,
        available_to_model_at TEXT NOT NULL,
        extractor_version TEXT NOT NULL,
        ontology_version TEXT NOT NULL,
        data_snapshot_id TEXT NOT NULL,
        record_hash TEXT NOT NULL,
        inserted_at TEXT NOT NULL,
        CHECK (length(CAST(run_id AS BLOB)) > 0 AND length(CAST(extractor_version AS BLOB)) > 0),
        CHECK (length(CAST(ontology_version AS BLOB)) > 0 AND length(CAST(data_snapshot_id AS BLOB)) > 0),
        CHECK (information_cutoff <= generated_at AND generated_at <= available_to_model_at)
    )
    """,
    """
    CREATE INDEX idx_extraction_runs_available
        ON extraction_runs(available_to_model_at, generated_at, run_id)
    """,
    """
    CREATE INDEX idx_extraction_runs_source ON extraction_runs(evidence_id, available_to_model_at)
    """,
    """
    CREATE TRIGGER extraction_runs_reject_conflicting_insert
    BEFORE INSERT ON extraction_runs
    WHEN EXISTS (SELECT 1 FROM extraction_runs WHERE run_id = NEW.run_id)
    BEGIN
        SELECT RAISE(ABORT, 'extraction_runs is append-only: conflicting insert');
    END
    """,
    """
    CREATE TRIGGER extraction_runs_require_existing_evidence
    BEFORE INSERT ON extraction_runs
    WHEN NOT EXISTS (SELECT 1 FROM evidence_records WHERE evidence_id = NEW.evidence_id)
      OR NOT EXISTS (SELECT 1 FROM evidence_records WHERE evidence_id = NEW.rules_evidence_id)
    BEGIN
        SELECT RAISE(ABORT, 'extraction source and rules evidence must already exist');
    END
    """,
    """
    CREATE TRIGGER extraction_runs_reject_future_evidence
    BEFORE INSERT ON extraction_runs
    WHEN EXISTS (
        SELECT 1 FROM evidence_records WHERE evidence_id IN (NEW.evidence_id, NEW.rules_evidence_id)
          AND available_to_model_at > NEW.information_cutoff
    )
    BEGIN
        SELECT RAISE(ABORT, 'extraction evidence was unavailable at the information cutoff');
    END
    """,
    """
    CREATE TRIGGER extraction_runs_require_rules_hash
    BEFORE INSERT ON extraction_runs
    WHEN EXISTS (
        SELECT 1 FROM evidence_records WHERE evidence_id = NEW.rules_evidence_id
          AND content_hash <> NEW.rules_content_hash
    )
    BEGIN
        SELECT RAISE(ABORT, 'extraction rules hash must match its persisted evidence');
    END
    """,
) + _immutable_triggers("research_reviews") + _immutable_triggers("extraction_runs")


_ANALYTICAL_PROVENANCE_COLUMNS = """
    evidence_ids_json TEXT NOT NULL,
    information_cutoff TEXT NOT NULL,
    generated_at TEXT NOT NULL,
    available_to_model_at TEXT NOT NULL,
    method_version TEXT NOT NULL CHECK (length(CAST(method_version AS BLOB)) > 0),
    model_version TEXT NOT NULL CHECK (length(CAST(model_version AS BLOB)) > 0),
    prompt_version TEXT NOT NULL CHECK (length(CAST(prompt_version AS BLOB)) > 0),
    ontology_version TEXT NOT NULL CHECK (length(CAST(ontology_version AS BLOB)) > 0),
    data_snapshot_id TEXT NOT NULL CHECK (length(CAST(data_snapshot_id AS BLOB)) > 0),
    record_hash TEXT NOT NULL,
    inserted_at TEXT NOT NULL,
    CHECK (information_cutoff <= generated_at AND generated_at <= available_to_model_at)
"""

_TEMPORAL_GRAPH_STATEMENTS = (
    "CREATE TABLE event_assemblies ("
    "assembly_id TEXT PRIMARY KEY NOT NULL CHECK (length(CAST(assembly_id AS BLOB)) > 0), "
    "event_id TEXT NOT NULL UNIQUE REFERENCES events(event_id) ON DELETE RESTRICT, "
    "claim_ids_json TEXT NOT NULL, mention_ids_json TEXT NOT NULL, "
    "entity_version_ids_json TEXT NOT NULL, review_ids_json TEXT NOT NULL, "
    + _ANALYTICAL_PROVENANCE_COLUMNS + ")",
    "CREATE TABLE temporal_graph_snapshots ("
    "snapshot_id TEXT PRIMARY KEY NOT NULL CHECK (length(CAST(snapshot_id AS BLOB)) > 0), "
    "assembly_id TEXT NOT NULL REFERENCES event_assemblies(assembly_id) ON DELETE RESTRICT, "
    "edge_ids_json TEXT NOT NULL, entity_version_ids_json TEXT NOT NULL, "
    "review_ids_json TEXT NOT NULL, horizon TEXT NOT NULL CHECK (horizon IN ("
    "'market_1d_5d', 'tactical_1w_12w', 'fundamental_1q_8q', 'structural_2y_5y')), "
    + _ANALYTICAL_PROVENANCE_COLUMNS + ")",
    "CREATE INDEX idx_assemblies_available ON event_assemblies(available_to_model_at, assembly_id)",
    "CREATE INDEX idx_graph_snapshots_available ON temporal_graph_snapshots(available_to_model_at, snapshot_id)",
    """
    CREATE TRIGGER event_assemblies_reject_conflicting_insert
    BEFORE INSERT ON event_assemblies
    WHEN EXISTS (SELECT 1 FROM event_assemblies
                 WHERE assembly_id = NEW.assembly_id OR event_id = NEW.event_id)
    BEGIN
        SELECT RAISE(ABORT, 'event_assemblies is append-only: conflicting insert');
    END
    """,
    """
    CREATE TRIGGER event_assemblies_require_event_time
    BEFORE INSERT ON event_assemblies
    WHEN NOT EXISTS (SELECT 1 FROM events WHERE event_id = NEW.event_id
                     AND available_to_model_at = NEW.available_to_model_at)
    BEGIN
        SELECT RAISE(ABORT, 'assembly requires an event with matching availability');
    END
    """,
    """
    CREATE TRIGGER temporal_graph_snapshots_reject_conflicting_insert
    BEFORE INSERT ON temporal_graph_snapshots
    WHEN EXISTS (SELECT 1 FROM temporal_graph_snapshots WHERE snapshot_id = NEW.snapshot_id)
    BEGIN
        SELECT RAISE(ABORT, 'temporal_graph_snapshots is append-only: conflicting insert');
    END
    """,
    """
    CREATE TRIGGER temporal_graph_snapshots_require_visible_assembly
    BEFORE INSERT ON temporal_graph_snapshots
    WHEN NOT EXISTS (SELECT 1 FROM event_assemblies WHERE assembly_id = NEW.assembly_id
                     AND available_to_model_at <= NEW.information_cutoff)
    BEGIN
        SELECT RAISE(ABORT, 'graph requires a model-visible assembly at its cutoff');
    END
    """,
) + _immutable_triggers("event_assemblies") + _immutable_triggers("temporal_graph_snapshots")


MIGRATIONS = (
    Migration(
        version=1,
        name="initial_point_in_time_repository",
        statements=_BASE_STATEMENTS
        + tuple(
            statement
            for table in _IMMUTABLE_TABLES
            for statement in _immutable_triggers(table)
        ),
    ),
    Migration(
        version=2,
        name="source_registry",
        statements=_SOURCE_REGISTRY_STATEMENTS,
    ),
    Migration(
        version=3,
        name="deterministic_ingestion",
        statements=_INGESTION_STATEMENTS,
    ),
    Migration(
        version=4,
        name="article_family_relationships",
        statements=_ARTICLE_FAMILY_STATEMENTS,
    ),
    Migration(
        version=5,
        name="structured_claims",
        statements=_STRUCTURED_CLAIM_STATEMENTS,
    ),
    Migration(
        version=6,
        name="entity_registry_and_claim_mentions",
        statements=_ENTITY_REGISTRY_STATEMENTS,
    ),
    Migration(
        version=7,
        name="research_reviews_and_extraction_runs",
        statements=_REVIEW_EXTRACTION_STATEMENTS,
    ),
    Migration(
        version=8,
        name="event_assemblies_and_temporal_graph_snapshots",
        statements=_TEMPORAL_GRAPH_STATEMENTS,
    ),
)


def apply_migrations(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            applied_at TEXT NOT NULL
        )
        """
    )
    applied = {
        int(row[0])
        for row in connection.execute("SELECT version FROM schema_migrations")
    }
    for migration in MIGRATIONS:
        if migration.version in applied:
            continue
        applied_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        # A connection context manager does not begin a transaction for DDL.
        # A savepoint also composes with an existing caller-owned transaction.
        owns_transaction = not connection.in_transaction
        connection.execute("SAVEPOINT schema_migration")
        try:
            for statement in migration.statements:
                connection.execute(statement)
            connection.execute(
                "INSERT INTO schema_migrations(version, name, applied_at) VALUES (?, ?, ?)",
                (migration.version, migration.name, applied_at),
            )
            connection.execute("RELEASE SAVEPOINT schema_migration")
        except BaseException:
            if owns_transaction:
                # Releasing an outermost savepoint commits; retrying RELEASE
                # after a failed commit can encounter the same lock failure.
                connection.rollback()
            elif connection.in_transaction:
                connection.execute("ROLLBACK TO SAVEPOINT schema_migration")
                connection.execute("RELEASE SAVEPOINT schema_migration")
            raise
