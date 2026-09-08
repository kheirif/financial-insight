"""Append-only SQLite repository with point-in-time visibility controls."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Sequence
from uuid import uuid4

from .domain import (
    ClaimInput,
    EvidenceInput,
    EvidenceRecord,
    EvidenceRelation,
    EventInput,
    InsertOutcome,
    require_aware_utc,
)


class AppendOnlyViolation(RuntimeError):
    """Raised when a caller attempts to mutate immutable research history."""


class IntegrityViolation(RuntimeError):
    """Raised when lineage or referential-integrity rules are violated."""


def _to_db_time(value: datetime) -> str:
    return require_aware_utc(value, "timestamp").isoformat(timespec="microseconds")


def _from_db_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise IntegrityViolation("database contains a naive timestamp")
    return parsed.astimezone(timezone.utc)


def _json(value: object | None) -> str:
    return json.dumps(value or {}, sort_keys=True, separators=(",", ":"), default=str)


_SCHEMA = r"""
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS evidence_records (
    evidence_id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL,
    canonical_uri TEXT NOT NULL,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    content_hash TEXT NOT NULL CHECK(length(content_hash) = 64),
    first_published_at TEXT NOT NULL,
    last_updated_at TEXT NOT NULL,
    retrieved_at TEXT NOT NULL,
    available_to_model_at TEXT NOT NULL,
    relation TEXT NOT NULL CHECK(
        relation IN ('original','correction','confirmation','denial','supersession')
    ),
    prior_evidence_id TEXT REFERENCES evidence_records(evidence_id),
    metadata_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(source_id, canonical_uri, content_hash),
    CHECK(
        (relation = 'original' AND prior_evidence_id IS NULL)
        OR
        (relation <> 'original' AND prior_evidence_id IS NOT NULL)
    )
);

CREATE INDEX IF NOT EXISTS idx_evidence_as_of
    ON evidence_records(available_to_model_at, evidence_id);
CREATE INDEX IF NOT EXISTS idx_evidence_uri_history
    ON evidence_records(canonical_uri, available_to_model_at, evidence_id);
CREATE INDEX IF NOT EXISTS idx_evidence_hash
    ON evidence_records(content_hash);

CREATE TABLE IF NOT EXISTS evidence_lineage (
    child_evidence_id TEXT PRIMARY KEY REFERENCES evidence_records(evidence_id),
    parent_evidence_id TEXT NOT NULL REFERENCES evidence_records(evidence_id),
    relation TEXT NOT NULL CHECK(
        relation IN ('correction','confirmation','denial','supersession')
    ),
    created_at TEXT NOT NULL,
    CHECK(child_evidence_id <> parent_evidence_id)
);

CREATE TABLE IF NOT EXISTS events (
    event_id TEXT PRIMARY KEY,
    event_type TEXT NOT NULL,
    summary TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    available_to_model_at TEXT NOT NULL,
    metadata_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_as_of
    ON events(available_to_model_at, event_id);

CREATE TABLE IF NOT EXISTS event_evidence (
    event_id TEXT NOT NULL REFERENCES events(event_id),
    evidence_id TEXT NOT NULL REFERENCES evidence_records(evidence_id),
    link_role TEXT NOT NULL DEFAULT 'supporting',
    created_at TEXT NOT NULL,
    PRIMARY KEY(event_id, evidence_id, link_role)
);

CREATE TABLE IF NOT EXISTS claims (
    claim_id TEXT PRIMARY KEY,
    event_id TEXT NOT NULL REFERENCES events(event_id),
    evidence_id TEXT NOT NULL REFERENCES evidence_records(evidence_id),
    claim_text TEXT NOT NULL,
    status TEXT NOT NULL CHECK(
        status IN ('rumor','reported','corroborated','confirmed','denied','superseded')
    ),
    observed_at TEXT NOT NULL,
    available_to_model_at TEXT NOT NULL,
    prior_claim_id TEXT REFERENCES claims(claim_id),
    metadata_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    CHECK(prior_claim_id IS NULL OR prior_claim_id <> claim_id)
);
CREATE INDEX IF NOT EXISTS idx_claims_as_of
    ON claims(available_to_model_at, claim_id);
CREATE INDEX IF NOT EXISTS idx_claims_event
    ON claims(event_id, available_to_model_at, claim_id);

CREATE TABLE IF NOT EXISTS causal_hypotheses (
    hypothesis_id TEXT PRIMARY KEY,
    source_node TEXT NOT NULL,
    target_node TEXT NOT NULL,
    expected_direction INTEGER NOT NULL CHECK(expected_direction IN (-1, 0, 1)),
    lag_min_days INTEGER NOT NULL CHECK(lag_min_days >= 0),
    lag_max_days INTEGER NOT NULL CHECK(lag_max_days >= lag_min_days),
    prior_probability REAL NOT NULL CHECK(prior_probability BETWEEN 0.0 AND 1.0),
    posterior_probability REAL NOT NULL CHECK(posterior_probability BETWEEN 0.0 AND 1.0),
    mechanism TEXT NOT NULL,
    falsifier TEXT NOT NULL,
    available_to_model_at TEXT NOT NULL,
    metadata_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_hypotheses_as_of
    ON causal_hypotheses(available_to_model_at, hypothesis_id);

CREATE TABLE IF NOT EXISTS scenarios (
    scenario_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    probability REAL NOT NULL CHECK(probability BETWEEN 0.0 AND 1.0),
    horizon TEXT NOT NULL,
    assumptions_json TEXT NOT NULL,
    available_to_model_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_scenarios_as_of
    ON scenarios(available_to_model_at, scenario_id);

CREATE TABLE IF NOT EXISTS forecasts (
    forecast_id TEXT PRIMARY KEY,
    subject TEXT NOT NULL,
    target_metric TEXT NOT NULL,
    horizon TEXT NOT NULL,
    forecast_distribution_json TEXT NOT NULL,
    evidence_cutoff_at TEXT NOT NULL,
    available_to_model_at TEXT NOT NULL,
    model_version TEXT NOT NULL,
    created_at TEXT NOT NULL,
    CHECK(evidence_cutoff_at <= available_to_model_at)
);
CREATE INDEX IF NOT EXISTS idx_forecasts_as_of
    ON forecasts(available_to_model_at, forecast_id);

CREATE TRIGGER IF NOT EXISTS evidence_records_no_update
BEFORE UPDATE ON evidence_records
BEGIN
    SELECT RAISE(ABORT, 'evidence_records are append-only');
END;
CREATE TRIGGER IF NOT EXISTS evidence_records_no_delete
BEFORE DELETE ON evidence_records
BEGIN
    SELECT RAISE(ABORT, 'evidence_records are append-only');
END;
CREATE TRIGGER IF NOT EXISTS evidence_lineage_no_update
BEFORE UPDATE ON evidence_lineage
BEGIN
    SELECT RAISE(ABORT, 'evidence_lineage is append-only');
END;
CREATE TRIGGER IF NOT EXISTS evidence_lineage_no_delete
BEFORE DELETE ON evidence_lineage
BEGIN
    SELECT RAISE(ABORT, 'evidence_lineage is append-only');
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
    SELECT RAISE(ABORT, 'event_evidence is append-only');
END;
CREATE TRIGGER IF NOT EXISTS event_evidence_no_delete
BEFORE DELETE ON event_evidence
BEGIN
    SELECT RAISE(ABORT, 'event_evidence is append-only');
END;
CREATE TRIGGER IF NOT EXISTS claims_no_update
BEFORE UPDATE ON claims
BEGIN
    SELECT RAISE(ABORT, 'claims are append-only');
END;
CREATE TRIGGER IF NOT EXISTS claims_no_delete
BEFORE DELETE ON claims
BEGIN
    SELECT RAISE(ABORT, 'claims are append-only');
END;
CREATE TRIGGER IF NOT EXISTS causal_hypotheses_no_update
BEFORE UPDATE ON causal_hypotheses
BEGIN
    SELECT RAISE(ABORT, 'causal_hypotheses are append-only');
END;
CREATE TRIGGER IF NOT EXISTS causal_hypotheses_no_delete
BEFORE DELETE ON causal_hypotheses
BEGIN
    SELECT RAISE(ABORT, 'causal_hypotheses are append-only');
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
"""


class SQLiteResearchRepository:
    """SQLite-backed append-only store for causal research artifacts.

    The repository owns its connection.  Use it as a context manager or call
    :meth:`close` when finished.
    """

    def __init__(self, database: str | Path = ":memory:") -> None:
        self._connection = sqlite3.connect(str(database), isolation_level=None)
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA foreign_keys = ON")
        self._connection.execute("PRAGMA journal_mode = WAL")
        self._connection.execute("PRAGMA busy_timeout = 5000")
        self.initialize_schema()

    @property
    def connection(self) -> sqlite3.Connection:
        """Expose the connection for read-only inspection and migration tests."""

        return self._connection

    def __enter__(self) -> "SQLiteResearchRepository":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._connection.close()

    def initialize_schema(self) -> None:
        self._connection.executescript(_SCHEMA)
        self._connection.execute(
            "INSERT OR IGNORE INTO schema_migrations(version, applied_at) VALUES(1, ?)",
            (_to_db_time(datetime.now(timezone.utc)),),
        )

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        self._connection.execute("BEGIN IMMEDIATE")
        try:
            yield self._connection
        except Exception:
            self._connection.execute("ROLLBACK")
            raise
        else:
            self._connection.execute("COMMIT")

    def insert_evidence(self, item: EvidenceInput) -> InsertOutcome:
        """Insert one immutable evidence version, idempotently.

        Exact duplicate retries are identified by source, canonical URI, and
        content hash.  The original persisted record is returned unchanged.
        Identical content from another source remains a separate record.
        """

        existing = self._find_exact_evidence(
            item.source_id, item.canonical_uri, str(item.content_hash)
        )
        if existing is not None:
            return InsertOutcome(existing, created=False)

        if item.prior_evidence_id is not None:
            parent = self.get_evidence(item.prior_evidence_id)
            if parent is None:
                raise IntegrityViolation(
                    f"prior evidence does not exist: {item.prior_evidence_id}"
                )

        evidence_id = item.evidence_id or str(uuid4())
        created_at = datetime.now(timezone.utc)
        values = (
            evidence_id,
            item.source_id,
            item.canonical_uri,
            item.title,
            item.content,
            item.content_hash,
            _to_db_time(item.first_published_at),
            _to_db_time(item.last_updated_at),
            _to_db_time(item.retrieved_at),
            _to_db_time(item.available_to_model_at),
            item.relation.value,
            item.prior_evidence_id,
            _json(item.metadata),
            _to_db_time(created_at),
        )

        try:
            with self._transaction() as connection:
                connection.execute(
                    """
                    INSERT INTO evidence_records(
                        evidence_id, source_id, canonical_uri, title, content,
                        content_hash, first_published_at, last_updated_at,
                        retrieved_at, available_to_model_at, relation,
                        prior_evidence_id, metadata_json, created_at
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    values,
                )
                if item.prior_evidence_id is not None:
                    connection.execute(
                        """
                        INSERT INTO evidence_lineage(
                            child_evidence_id, parent_evidence_id, relation, created_at
                        ) VALUES(?,?,?,?)
                        """,
                        (
                            evidence_id,
                            item.prior_evidence_id,
                            item.relation.value,
                            _to_db_time(created_at),
                        ),
                    )
        except sqlite3.IntegrityError as exc:
            concurrent = self._find_exact_evidence(
                item.source_id, item.canonical_uri, str(item.content_hash)
            )
            if concurrent is not None:
                return InsertOutcome(concurrent, created=False)
            raise IntegrityViolation(str(exc)) from exc

        record = self.get_evidence(evidence_id)
        if record is None:  # defensive: transaction committed but row not readable
            raise IntegrityViolation("inserted evidence could not be reloaded")
        return InsertOutcome(record, created=True)

    def get_evidence(self, evidence_id: str) -> EvidenceRecord | None:
        row = self._connection.execute(
            "SELECT * FROM evidence_records WHERE evidence_id = ?", (evidence_id,)
        ).fetchone()
        return self._row_to_evidence(row) if row is not None else None

    def list_evidence_as_of(
        self,
        as_of: datetime,
        *,
        source_id: str | None = None,
        canonical_uri: str | None = None,
    ) -> list[EvidenceRecord]:
        """Return only evidence that was available to the model by ``as_of``."""

        clauses = ["available_to_model_at <= ?"]
        params: list[str] = [_to_db_time(as_of)]
        if source_id is not None:
            clauses.append("source_id = ?")
            params.append(source_id)
        if canonical_uri is not None:
            clauses.append("canonical_uri = ?")
            params.append(canonical_uri)
        rows = self._connection.execute(
            f"""
            SELECT * FROM evidence_records
            WHERE {' AND '.join(clauses)}
            ORDER BY available_to_model_at, evidence_id
            """,
            params,
        ).fetchall()
        return [self._row_to_evidence(row) for row in rows]

    def evidence_history(self, canonical_uri: str) -> list[EvidenceRecord]:
        rows = self._connection.execute(
            """
            SELECT * FROM evidence_records
            WHERE canonical_uri = ?
            ORDER BY available_to_model_at, created_at, evidence_id
            """,
            (canonical_uri,),
        ).fetchall()
        return [self._row_to_evidence(row) for row in rows]

    def lineage_for(self, evidence_id: str) -> list[tuple[str, str, EvidenceRelation]]:
        rows = self._connection.execute(
            """
            SELECT child_evidence_id, parent_evidence_id, relation
            FROM evidence_lineage
            WHERE child_evidence_id = ? OR parent_evidence_id = ?
            ORDER BY created_at, child_evidence_id
            """,
            (evidence_id, evidence_id),
        ).fetchall()
        return [
            (row["child_evidence_id"], row["parent_evidence_id"], EvidenceRelation(row["relation"]))
            for row in rows
        ]

    def insert_event(self, item: EventInput) -> bool:
        """Insert an immutable event.  Exact ID retries are idempotent."""

        existing = self._connection.execute(
            "SELECT * FROM events WHERE event_id = ?", (item.event_id,)
        ).fetchone()
        if existing is not None:
            same = (
                existing["event_type"] == item.event_type
                and existing["summary"] == item.summary
                and existing["occurred_at"] == _to_db_time(item.occurred_at)
                and existing["available_to_model_at"]
                == _to_db_time(item.available_to_model_at)
                and existing["metadata_json"] == _json(item.metadata)
            )
            if not same:
                raise IntegrityViolation(
                    f"event_id already exists with different content: {item.event_id}"
                )
            return False
        try:
            with self._transaction() as connection:
                connection.execute(
                    """
                    INSERT INTO events(
                        event_id, event_type, summary, occurred_at,
                        available_to_model_at, metadata_json, created_at
                    ) VALUES(?,?,?,?,?,?,?)
                    """,
                    (
                        item.event_id,
                        item.event_type,
                        item.summary,
                        _to_db_time(item.occurred_at),
                        _to_db_time(item.available_to_model_at),
                        _json(item.metadata),
                        _to_db_time(datetime.now(timezone.utc)),
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise IntegrityViolation(str(exc)) from exc
        return True

    def link_event_evidence(
        self, event_id: str, evidence_id: str, *, link_role: str = "supporting"
    ) -> bool:
        if not link_role.strip():
            raise ValueError("link_role must be non-empty")
        try:
            with self._transaction() as connection:
                cursor = connection.execute(
                    """
                    INSERT OR IGNORE INTO event_evidence(
                        event_id, evidence_id, link_role, created_at
                    ) VALUES(?,?,?,?)
                    """,
                    (
                        event_id,
                        evidence_id,
                        link_role,
                        _to_db_time(datetime.now(timezone.utc)),
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise IntegrityViolation(str(exc)) from exc
        return cursor.rowcount == 1

    def insert_claim(self, item: ClaimInput) -> bool:
        if item.prior_claim_id is not None:
            prior = self._connection.execute(
                "SELECT claim_id FROM claims WHERE claim_id = ?", (item.prior_claim_id,)
            ).fetchone()
            if prior is None:
                raise IntegrityViolation(
                    f"prior claim does not exist: {item.prior_claim_id}"
                )
        existing = self._connection.execute(
            "SELECT * FROM claims WHERE claim_id = ?", (item.claim_id,)
        ).fetchone()
        if existing is not None:
            raise IntegrityViolation(f"claim_id already exists: {item.claim_id}")
        try:
            with self._transaction() as connection:
                connection.execute(
                    """
                    INSERT INTO claims(
                        claim_id, event_id, evidence_id, claim_text, status,
                        observed_at, available_to_model_at, prior_claim_id,
                        metadata_json, created_at
                    ) VALUES(?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        item.claim_id,
                        item.event_id,
                        item.evidence_id,
                        item.claim_text,
                        item.status.value,
                        _to_db_time(item.observed_at),
                        _to_db_time(item.available_to_model_at),
                        item.prior_claim_id,
                        _json(item.metadata),
                        _to_db_time(datetime.now(timezone.utc)),
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise IntegrityViolation(str(exc)) from exc
        return True

    def list_claims_as_of(
        self, as_of: datetime, *, event_id: str | None = None
    ) -> list[dict[str, object]]:
        clauses = ["available_to_model_at <= ?"]
        params: list[str] = [_to_db_time(as_of)]
        if event_id is not None:
            clauses.append("event_id = ?")
            params.append(event_id)
        rows = self._connection.execute(
            f"""
            SELECT * FROM claims
            WHERE {' AND '.join(clauses)}
            ORDER BY available_to_model_at, claim_id
            """,
            params,
        ).fetchall()
        return [dict(row) for row in rows]

    def update_evidence(self, *_: object, **__: object) -> None:
        raise AppendOnlyViolation("evidence records cannot be updated")

    def delete_evidence(self, *_: object, **__: object) -> None:
        raise AppendOnlyViolation("evidence records cannot be deleted")

    def update_claim(self, *_: object, **__: object) -> None:
        raise AppendOnlyViolation("claims cannot be updated")

    def delete_claim(self, *_: object, **__: object) -> None:
        raise AppendOnlyViolation("claims cannot be deleted")

    def table_count(self, table_name: str) -> int:
        allowed = {
            "evidence_records",
            "evidence_lineage",
            "events",
            "event_evidence",
            "claims",
            "causal_hypotheses",
            "scenarios",
            "forecasts",
        }
        if table_name not in allowed:
            raise ValueError("unsupported table")
        row = self._connection.execute(
            f"SELECT COUNT(*) AS count FROM {table_name}"
        ).fetchone()
        return int(row["count"])

    def _find_exact_evidence(
        self, source_id: str, canonical_uri: str, content_hash: str
    ) -> EvidenceRecord | None:
        row = self._connection.execute(
            """
            SELECT * FROM evidence_records
            WHERE source_id = ? AND canonical_uri = ? AND content_hash = ?
            """,
            (source_id, canonical_uri, content_hash),
        ).fetchone()
        return self._row_to_evidence(row) if row is not None else None

    @staticmethod
    def _row_to_evidence(row: sqlite3.Row) -> EvidenceRecord:
        return EvidenceRecord(
            evidence_id=row["evidence_id"],
            source_id=row["source_id"],
            canonical_uri=row["canonical_uri"],
            title=row["title"],
            content=row["content"],
            content_hash=row["content_hash"],
            first_published_at=_from_db_time(row["first_published_at"]),
            last_updated_at=_from_db_time(row["last_updated_at"]),
            retrieved_at=_from_db_time(row["retrieved_at"]),
            available_to_model_at=_from_db_time(row["available_to_model_at"]),
            relation=EvidenceRelation(row["relation"]),
            prior_evidence_id=row["prior_evidence_id"],
            metadata=json.loads(row["metadata_json"]),
            created_at=_from_db_time(row["created_at"]),
        )
