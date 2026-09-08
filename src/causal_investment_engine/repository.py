from __future__ import annotations

from datetime import datetime
import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable

from .contracts import (
    CausalEdge,
    Event,
    EvidenceLink,
    EvidenceRecord,
    EvidenceRelation,
    EvidenceStatus,
    Forecast,
    ScenarioSet,
    ensure_utc,
    to_payload,
)


class RepositoryError(RuntimeError):
    pass


class AppendOnlyViolation(RepositoryError):
    pass


class DuplicateEvidenceError(RepositoryError):
    pass


class FutureEvidenceError(RepositoryError):
    pass


_SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER NOT NULL
);

INSERT INTO schema_version(version)
SELECT 1
WHERE NOT EXISTS (SELECT 1 FROM schema_version);

CREATE TABLE IF NOT EXISTS evidence (
    evidence_id TEXT PRIMARY KEY,
    source_uri TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    source_type TEXT NOT NULL,
    status TEXT NOT NULL,
    first_published_at TEXT NOT NULL,
    last_updated_at TEXT NOT NULL,
    retrieved_at TEXT NOT NULL,
    available_to_model_at TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    UNIQUE(source_uri, content_sha256)
);

CREATE INDEX IF NOT EXISTS idx_evidence_asof
ON evidence(available_to_model_at, first_published_at);

CREATE TABLE IF NOT EXISTS evidence_links (
    link_id TEXT PRIMARY KEY,
    source_evidence_id TEXT NOT NULL REFERENCES evidence(evidence_id),
    target_evidence_id TEXT NOT NULL REFERENCES evidence(evidence_id),
    relation TEXT NOT NULL,
    rationale TEXT NOT NULL,
    created_at TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    UNIQUE(source_evidence_id, target_evidence_id, relation)
);

CREATE TABLE IF NOT EXISTS domain_records (
    record_type TEXT NOT NULL,
    record_id TEXT NOT NULL,
    as_of TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY(record_type, record_id)
);

CREATE INDEX IF NOT EXISTS idx_domain_records_asof
ON domain_records(record_type, as_of);

CREATE TRIGGER IF NOT EXISTS evidence_no_update
BEFORE UPDATE ON evidence
BEGIN SELECT RAISE(ABORT, 'append-only: evidence update forbidden'); END;

CREATE TRIGGER IF NOT EXISTS evidence_no_delete
BEFORE DELETE ON evidence
BEGIN SELECT RAISE(ABORT, 'append-only: evidence delete forbidden'); END;

CREATE TRIGGER IF NOT EXISTS evidence_links_no_update
BEFORE UPDATE ON evidence_links
BEGIN SELECT RAISE(ABORT, 'append-only: evidence link update forbidden'); END;

CREATE TRIGGER IF NOT EXISTS evidence_links_no_delete
BEFORE DELETE ON evidence_links
BEGIN SELECT RAISE(ABORT, 'append-only: evidence link delete forbidden'); END;

CREATE TRIGGER IF NOT EXISTS domain_records_no_update
BEFORE UPDATE ON domain_records
BEGIN SELECT RAISE(ABORT, 'append-only: domain record update forbidden'); END;

CREATE TRIGGER IF NOT EXISTS domain_records_no_delete
BEFORE DELETE ON domain_records
BEGIN SELECT RAISE(ABORT, 'append-only: domain record delete forbidden'); END;
"""


def _iso(value: datetime) -> str:
    return ensure_utc(value, "datetime").isoformat()


def _dt(value: str) -> datetime:
    return datetime.fromisoformat(value)


class SQLiteRepository:
    """Append-only point-in-time repository.

    Repository methods never expose update or delete operations. SQLite
    triggers protect immutability even if another code path issues SQL directly.
    """

    def __init__(self, path: str | Path = ":memory:") -> None:
        self.path = str(path)
        self._connection = sqlite3.connect(self.path)
        self._connection.row_factory = sqlite3.Row
        self._connection.executescript(_SCHEMA)
        self._connection.commit()

    def __enter__(self) -> "SQLiteRepository":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._connection.close()

    @property
    def schema_version(self) -> int:
        row = self._connection.execute(
            "SELECT version FROM schema_version ORDER BY version DESC LIMIT 1"
        ).fetchone()
        return int(row["version"])

    def add_evidence(self, record: EvidenceRecord) -> tuple[EvidenceRecord, bool]:
        payload = json.dumps(to_payload(record), sort_keys=True, separators=(",", ":"))
        try:
            with self._connection:
                self._connection.execute(
                    """
                    INSERT INTO evidence(
                        evidence_id, source_uri, title, body, source_type, status,
                        first_published_at, last_updated_at, retrieved_at,
                        available_to_model_at, content_sha256, payload_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        record.evidence_id,
                        record.source_uri,
                        record.title,
                        record.body,
                        record.source_type,
                        record.status.value,
                        _iso(record.first_published_at),
                        _iso(record.last_updated_at),
                        _iso(record.retrieved_at),
                        _iso(record.available_to_model_at),
                        record.content_sha256,
                        payload,
                    ),
                )
            return record, True
        except sqlite3.IntegrityError as exc:
            row = self._connection.execute(
                """
                SELECT payload_json FROM evidence
                WHERE source_uri = ? AND content_sha256 = ?
                """,
                (record.source_uri, record.content_sha256),
            ).fetchone()
            if row is None:
                raise DuplicateEvidenceError(str(exc)) from exc
            existing = self._evidence_from_payload(json.loads(row["payload_json"]))
            return existing, False

    def get_evidence(self, evidence_id: str) -> EvidenceRecord | None:
        row = self._connection.execute(
            "SELECT payload_json FROM evidence WHERE evidence_id = ?",
            (evidence_id,),
        ).fetchone()
        if row is None:
            return None
        return self._evidence_from_payload(json.loads(row["payload_json"]))

    def list_evidence_as_of(
        self, as_of: datetime, source_uri: str | None = None
    ) -> list[EvidenceRecord]:
        params: list[Any] = [_iso(as_of)]
        where = "available_to_model_at <= ?"
        if source_uri is not None:
            where += " AND source_uri = ?"
            params.append(source_uri)
        rows = self._connection.execute(
            f"""
            SELECT payload_json FROM evidence
            WHERE {where}
            ORDER BY available_to_model_at, first_published_at, evidence_id
            """,
            params,
        ).fetchall()
        return [
            self._evidence_from_payload(json.loads(row["payload_json"])) for row in rows
        ]

    def add_evidence_link(self, link: EvidenceLink) -> None:
        self._require_evidence_ids(
            (link.source_evidence_id, link.target_evidence_id)
        )
        payload = json.dumps(to_payload(link), sort_keys=True, separators=(",", ":"))
        try:
            with self._connection:
                self._connection.execute(
                    """
                    INSERT INTO evidence_links(
                        link_id, source_evidence_id, target_evidence_id,
                        relation, rationale, created_at, payload_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        link.link_id,
                        link.source_evidence_id,
                        link.target_evidence_id,
                        link.relation.value,
                        link.rationale,
                        _iso(link.created_at),
                        payload,
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise RepositoryError(str(exc)) from exc

    def list_evidence_links(self, evidence_id: str) -> list[EvidenceLink]:
        rows = self._connection.execute(
            """
            SELECT payload_json FROM evidence_links
            WHERE source_evidence_id = ? OR target_evidence_id = ?
            ORDER BY created_at, link_id
            """,
            (evidence_id, evidence_id),
        ).fetchall()
        result: list[EvidenceLink] = []
        for row in rows:
            value = json.loads(row["payload_json"])
            result.append(
                EvidenceLink(
                    link_id=value["link_id"],
                    source_evidence_id=value["source_evidence_id"],
                    target_evidence_id=value["target_evidence_id"],
                    relation=EvidenceRelation(value["relation"]),
                    rationale=value["rationale"],
                    created_at=_dt(value["created_at"]),
                )
            )
        return result

    def add_event(self, event: Event) -> None:
        self._require_available(event.evidence_ids, event.as_of)
        self._insert_domain("event", event.event_id, event.as_of, event)

    def add_causal_edge(self, edge: CausalEdge) -> None:
        self._require_available(edge.evidence_ids, edge.as_of)
        self._insert_domain("causal_edge", edge.edge_id, edge.as_of, edge)

    def add_scenario_set(self, scenario_set: ScenarioSet) -> None:
        self._require_available(scenario_set.evidence_ids, scenario_set.as_of)
        self._insert_domain(
            "scenario_set",
            scenario_set.scenario_set_id,
            scenario_set.as_of,
            scenario_set,
        )

    def add_forecast(self, forecast: Forecast) -> None:
        self._require_available(forecast.evidence_ids, forecast.as_of)
        if forecast.scenario_set_id is not None:
            row = self._connection.execute(
                """
                SELECT 1 FROM domain_records
                WHERE record_type = 'scenario_set' AND record_id = ?
                """,
                (forecast.scenario_set_id,),
            ).fetchone()
            if row is None:
                raise RepositoryError("scenario_set_id does not exist")
        self._insert_domain(
            "forecast", forecast.forecast_id, forecast.as_of, forecast
        )

    def list_domain_payloads(
        self, record_type: str, as_of: datetime
    ) -> list[dict[str, Any]]:
        rows = self._connection.execute(
            """
            SELECT payload_json FROM domain_records
            WHERE record_type = ? AND as_of <= ?
            ORDER BY as_of, record_id
            """,
            (record_type, _iso(as_of)),
        ).fetchall()
        return [json.loads(row["payload_json"]) for row in rows]

    def _insert_domain(
        self, record_type: str, record_id: str, as_of: datetime, value: Any
    ) -> None:
        payload = json.dumps(to_payload(value), sort_keys=True, separators=(",", ":"))
        try:
            with self._connection:
                self._connection.execute(
                    """
                    INSERT INTO domain_records(
                        record_type, record_id, as_of, payload_json
                    ) VALUES (?, ?, ?, ?)
                    """,
                    (record_type, record_id, _iso(as_of), payload),
                )
        except sqlite3.IntegrityError as exc:
            raise RepositoryError(str(exc)) from exc

    def _require_evidence_ids(self, evidence_ids: Iterable[str]) -> None:
        for evidence_id in evidence_ids:
            if self.get_evidence(evidence_id) is None:
                raise RepositoryError(f"evidence_id does not exist: {evidence_id}")

    def _require_available(
        self, evidence_ids: Iterable[str], as_of: datetime
    ) -> None:
        as_of = ensure_utc(as_of, "as_of")
        self._require_evidence_ids(evidence_ids)
        for evidence_id in evidence_ids:
            row = self._connection.execute(
                """
                SELECT available_to_model_at FROM evidence
                WHERE evidence_id = ?
                """,
                (evidence_id,),
            ).fetchone()
            available = _dt(row["available_to_model_at"])
            if available > as_of:
                raise FutureEvidenceError(
                    f"{evidence_id} became available at {available.isoformat()}, "
                    f"after analysis time {as_of.isoformat()}"
                )

    @staticmethod
    def _evidence_from_payload(value: dict[str, Any]) -> EvidenceRecord:
        return EvidenceRecord(
            evidence_id=value["evidence_id"],
            source_uri=value["source_uri"],
            title=value["title"],
            body=value["body"],
            source_type=value["source_type"],
            status=EvidenceStatus(value["status"]),
            first_published_at=_dt(value["first_published_at"]),
            last_updated_at=_dt(value["last_updated_at"]),
            retrieved_at=_dt(value["retrieved_at"]),
            available_to_model_at=_dt(value["available_to_model_at"]),
            content_sha256=value["content_sha256"],
        )

    # Intentional test hook: direct SQL should still be stopped by DB triggers.
    def _execute_unsafe_for_test(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        try:
            with self._connection:
                self._connection.execute(sql, params)
        except sqlite3.DatabaseError as exc:
            if "append-only" in str(exc):
                raise AppendOnlyViolation(str(exc)) from exc
            raise
