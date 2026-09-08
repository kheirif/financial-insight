PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);

INSERT OR IGNORE INTO schema_migrations(version, applied_at)
VALUES (1, strftime('%Y-%m-%dT%H:%M:%fZ', 'now'));

CREATE TABLE IF NOT EXISTS evidence (
    evidence_id TEXT PRIMARY KEY,
    source_uri TEXT NOT NULL,
    source_name TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    kind TEXT NOT NULL,
    claim_status TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    first_published_at TEXT NOT NULL,
    last_updated_at TEXT NOT NULL,
    retrieved_at TEXT NOT NULL,
    available_to_model_at TEXT NOT NULL,
    parent_evidence_id TEXT NULL REFERENCES evidence(evidence_id),
    metadata_json TEXT NOT NULL,
    inserted_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE(source_uri, content_hash)
);

CREATE INDEX IF NOT EXISTS idx_evidence_available
ON evidence(available_to_model_at, evidence_id);

CREATE INDEX IF NOT EXISTS idx_evidence_source
ON evidence(source_uri, available_to_model_at);

CREATE TABLE IF NOT EXISTS evidence_relations (
    relation_id TEXT PRIMARY KEY,
    from_evidence_id TEXT NOT NULL REFERENCES evidence(evidence_id),
    to_evidence_id TEXT NOT NULL REFERENCES evidence(evidence_id),
    relation_type TEXT NOT NULL,
    created_at TEXT NOT NULL,
    available_to_model_at TEXT NOT NULL,
    inserted_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE(from_evidence_id, to_evidence_id, relation_type)
);

CREATE INDEX IF NOT EXISTS idx_evidence_relations_available
ON evidence_relations(available_to_model_at, relation_id);

CREATE TABLE IF NOT EXISTS events (
    event_id TEXT PRIMARY KEY,
    event_type TEXT NOT NULL,
    summary TEXT NOT NULL,
    occurred_at TEXT NULL,
    created_at TEXT NOT NULL,
    available_to_model_at TEXT NOT NULL,
    metadata_json TEXT NOT NULL,
    inserted_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE IF NOT EXISTS event_evidence (
    event_id TEXT NOT NULL REFERENCES events(event_id),
    evidence_id TEXT NOT NULL REFERENCES evidence(evidence_id),
    role TEXT NOT NULL,
    attached_at TEXT NOT NULL,
    PRIMARY KEY(event_id, evidence_id, role)
);

CREATE INDEX IF NOT EXISTS idx_event_evidence_time
ON event_evidence(event_id, attached_at, evidence_id);

CREATE TABLE IF NOT EXISTS causal_edges (
    edge_id TEXT PRIMARY KEY,
    source_node TEXT NOT NULL,
    target_node TEXT NOT NULL,
    sign INTEGER NOT NULL CHECK(sign IN (-1, 0, 1)),
    lag_min_days INTEGER NOT NULL CHECK(lag_min_days >= 0),
    lag_max_days INTEGER NOT NULL CHECK(lag_max_days >= lag_min_days),
    prior_probability REAL NOT NULL CHECK(prior_probability BETWEEN 0 AND 1),
    posterior_probability REAL NOT NULL CHECK(posterior_probability BETWEEN 0 AND 1),
    mechanism TEXT NOT NULL,
    falsifiers_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    available_to_model_at TEXT NOT NULL,
    inserted_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE IF NOT EXISTS causal_edge_evidence (
    edge_id TEXT NOT NULL REFERENCES causal_edges(edge_id),
    evidence_id TEXT NOT NULL REFERENCES evidence(evidence_id),
    PRIMARY KEY(edge_id, evidence_id)
);

CREATE TABLE IF NOT EXISTS forecasts (
    forecast_id TEXT PRIMARY KEY,
    event_id TEXT NOT NULL REFERENCES events(event_id),
    horizon TEXT NOT NULL,
    as_of TEXT NOT NULL,
    thesis TEXT NOT NULL,
    outcome_definition TEXT NOT NULL,
    probability REAL NOT NULL CHECK(probability BETWEEN 0 AND 1),
    created_at TEXT NOT NULL,
    available_to_model_at TEXT NOT NULL,
    inserted_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_forecasts_as_of
ON forecasts(as_of, forecast_id);

CREATE TABLE IF NOT EXISTS forecast_evidence (
    forecast_id TEXT NOT NULL REFERENCES forecasts(forecast_id),
    evidence_id TEXT NOT NULL REFERENCES evidence(evidence_id),
    PRIMARY KEY(forecast_id, evidence_id)
);

CREATE TABLE IF NOT EXISTS scenarios (
    scenario_id TEXT PRIMARY KEY,
    forecast_id TEXT NOT NULL REFERENCES forecasts(forecast_id),
    name TEXT NOT NULL,
    probability REAL NOT NULL CHECK(probability BETWEEN 0 AND 1),
    assumptions_json TEXT NOT NULL,
    outcomes_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    available_to_model_at TEXT NOT NULL,
    inserted_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE IF NOT EXISTS scenario_evidence (
    scenario_id TEXT NOT NULL REFERENCES scenarios(scenario_id),
    evidence_id TEXT NOT NULL REFERENCES evidence(evidence_id),
    PRIMARY KEY(scenario_id, evidence_id)
);

CREATE TRIGGER IF NOT EXISTS evidence_no_update
BEFORE UPDATE ON evidence
BEGIN
    SELECT RAISE(ABORT, 'evidence is append-only');
END;

CREATE TRIGGER IF NOT EXISTS evidence_no_delete
BEFORE DELETE ON evidence
BEGIN
    SELECT RAISE(ABORT, 'evidence is append-only');
END;

CREATE TRIGGER IF NOT EXISTS evidence_relations_no_update
BEFORE UPDATE ON evidence_relations
BEGIN
    SELECT RAISE(ABORT, 'evidence relations are append-only');
END;

CREATE TRIGGER IF NOT EXISTS evidence_relations_no_delete
BEFORE DELETE ON evidence_relations
BEGIN
    SELECT RAISE(ABORT, 'evidence relations are append-only');
END;

CREATE TRIGGER IF NOT EXISTS events_no_update
BEFORE UPDATE ON events
BEGIN
    SELECT RAISE(ABORT, 'events are append-only');
END;

CREATE TRIGGER IF NOT EXISTS events_no_delete
BEFORE DELETE ON events
BEGIN
    SELECT RAISE(ABORT, 'events are append-only');
END;

CREATE TRIGGER IF NOT EXISTS event_evidence_no_update
BEFORE UPDATE ON event_evidence
BEGIN
    SELECT RAISE(ABORT, 'event evidence is append-only');
END;

CREATE TRIGGER IF NOT EXISTS event_evidence_no_delete
BEFORE DELETE ON event_evidence
BEGIN
    SELECT RAISE(ABORT, 'event evidence is append-only');
END;

CREATE TRIGGER IF NOT EXISTS causal_edges_no_update
BEFORE UPDATE ON causal_edges
BEGIN
    SELECT RAISE(ABORT, 'causal edges are append-only');
END;

CREATE TRIGGER IF NOT EXISTS causal_edges_no_delete
BEFORE DELETE ON causal_edges
BEGIN
    SELECT RAISE(ABORT, 'causal edges are append-only');
END;

CREATE TRIGGER IF NOT EXISTS causal_edge_evidence_no_update
BEFORE UPDATE ON causal_edge_evidence
BEGIN
    SELECT RAISE(ABORT, 'causal edge evidence is append-only');
END;

CREATE TRIGGER IF NOT EXISTS causal_edge_evidence_no_delete
BEFORE DELETE ON causal_edge_evidence
BEGIN
    SELECT RAISE(ABORT, 'causal edge evidence is append-only');
END;

CREATE TRIGGER IF NOT EXISTS forecasts_no_update
BEFORE UPDATE ON forecasts
BEGIN
    SELECT RAISE(ABORT, 'forecasts are append-only');
END;

CREATE TRIGGER IF NOT EXISTS forecasts_no_delete
BEFORE DELETE ON forecasts
BEGIN
    SELECT RAISE(ABORT, 'forecasts are append-only');
END;

CREATE TRIGGER IF NOT EXISTS forecast_evidence_no_update
BEFORE UPDATE ON forecast_evidence
BEGIN
    SELECT RAISE(ABORT, 'forecast evidence is append-only');
END;

CREATE TRIGGER IF NOT EXISTS forecast_evidence_no_delete
BEFORE DELETE ON forecast_evidence
BEGIN
    SELECT RAISE(ABORT, 'forecast evidence is append-only');
END;

CREATE TRIGGER IF NOT EXISTS scenarios_no_update
BEFORE UPDATE ON scenarios
BEGIN
    SELECT RAISE(ABORT, 'scenarios are append-only');
END;

CREATE TRIGGER IF NOT EXISTS scenarios_no_delete
BEFORE DELETE ON scenarios
BEGIN
    SELECT RAISE(ABORT, 'scenarios are append-only');
END;

CREATE TRIGGER IF NOT EXISTS scenario_evidence_no_update
BEFORE UPDATE ON scenario_evidence
BEGIN
    SELECT RAISE(ABORT, 'scenario evidence is append-only');
END;

CREATE TRIGGER IF NOT EXISTS scenario_evidence_no_delete
BEFORE DELETE ON scenario_evidence
BEGIN
    SELECT RAISE(ABORT, 'scenario evidence is append-only');
END;
