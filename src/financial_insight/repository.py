from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from importlib.resources import files
import json
from pathlib import Path
import sqlite3
from typing import Iterator, Sequence

from .models import (
    CausalEdgeRecord,
    ClaimStatus,
    EventRecord,
    EvidenceKind,
    EvidenceRecord,
    EvidenceRelationRecord,
    ForecastHorizon,
    ForecastRecord,
    RelationType,
    ScenarioRecord,
    ensure_utc,
    format_datetime,
    parse_datetime,
)


class RepositoryError(RuntimeError):
    """Base repository exception."""


class ImmutableConflictError(RepositoryError):
    """An existing immutable identifier was reused with a different payload."""


class NotFoundError(RepositoryError):
    """A referenced immutable record does not exist."""


class PointInTimeViolation(RepositoryError):
    """An operation attempted to use information unavailable at its as-of time."""


class AppendDisposition(StrEnum):
    INSERTED = "inserted"
    EXISTING_IDENTICAL = "existing_identical"
    EXISTING_DUPLICATE = "existing_duplicate"


@dataclass(frozen=True, slots=True)
class AppendResult:
    record_id: str
    disposition: AppendDisposition


class SQLiteRepository:
    """Append-only SQLite repository with explicit point-in-time semantics."""

    def __init__(self, database: str | Path = ":memory:") -> None:
        self.database = str(database)
        self._connection = sqlite3.connect(self.database, isolation_level=None)
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA foreign_keys = ON")
        self._connection.execute("PRAGMA busy_timeout = 5000")
        schema = files("financial_insight").joinpath("schema.sql").read_text(encoding="utf-8")
        self._connection.executescript(schema)

    def close(self) -> None:
        self._connection.close()

    def __enter__(self) -> "SQLiteRepository":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        owns_transaction = not self._connection.in_transaction
        if owns_transaction:
            self._connection.execute("BEGIN IMMEDIATE")
        try:
            yield
        except Exception:
            if owns_transaction and self._connection.in_transaction:
                self._connection.rollback()
            raise
        else:
            if owns_transaction and self._connection.in_transaction:
                self._connection.commit()

    def append_evidence(self, record: EvidenceRecord) -> AppendResult:
        existing_row = self._connection.execute(
            "SELECT * FROM evidence WHERE evidence_id = ?",
            (record.evidence_id,),
        ).fetchone()
        if existing_row is not None:
            existing = self._evidence_from_row(existing_row)
            if existing == record:
                return AppendResult(record.evidence_id, AppendDisposition.EXISTING_IDENTICAL)
            raise ImmutableConflictError(
                f"evidence_id {record.evidence_id!r} already has a different payload"
            )

        duplicate = self._connection.execute(
            """
            SELECT evidence_id
            FROM evidence
            WHERE source_uri = ? AND content_hash = ?
            """,
            (record.source_uri, record.content_hash),
        ).fetchone()
        if duplicate is not None:
            return AppendResult(
                str(duplicate["evidence_id"]),
                AppendDisposition.EXISTING_DUPLICATE,
            )

        try:
            with self.transaction():
                self._connection.execute(
                    """
                    INSERT INTO evidence(
                        evidence_id, source_uri, source_name, title, body, kind,
                        claim_status, content_hash, first_published_at,
                        last_updated_at, retrieved_at, available_to_model_at,
                        parent_evidence_id, metadata_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        record.evidence_id,
                        record.source_uri,
                        record.source_name,
                        record.title,
                        record.body,
                        record.kind.value,
                        record.claim_status.value,
                        record.content_hash,
                        format_datetime(record.first_published_at),
                        format_datetime(record.last_updated_at),
                        format_datetime(record.retrieved_at),
                        format_datetime(record.available_to_model_at),
                        record.parent_evidence_id,
                        record.metadata_json,
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise RepositoryError(f"could not append evidence: {exc}") from exc
        return AppendResult(record.evidence_id, AppendDisposition.INSERTED)

    def get_evidence(self, evidence_id: str, *, as_of=None) -> EvidenceRecord | None:
        params: list[str] = [evidence_id]
        sql = "SELECT * FROM evidence WHERE evidence_id = ?"
        if as_of is not None:
            as_of = ensure_utc(as_of, "as_of")
            sql += " AND available_to_model_at <= ?"
            params.append(format_datetime(as_of))
        row = self._connection.execute(sql, params).fetchone()
        return None if row is None else self._evidence_from_row(row)

    def list_evidence_as_of(
        self,
        as_of,
        *,
        source_uri: str | None = None,
        event_id: str | None = None,
    ) -> list[EvidenceRecord]:
        as_of = ensure_utc(as_of, "as_of")
        cutoff = format_datetime(as_of)
        params: list[str] = []
        if event_id is None:
            sql = """
                SELECT e.*
                FROM evidence AS e
                WHERE e.available_to_model_at <= ?
            """
            params.append(cutoff)
        else:
            sql = """
                SELECT e.*
                FROM evidence AS e
                JOIN event_evidence AS ee ON ee.evidence_id = e.evidence_id
                JOIN events AS ev ON ev.event_id = ee.event_id
                WHERE ee.event_id = ?
                  AND e.available_to_model_at <= ?
                  AND ee.attached_at <= ?
                  AND ev.available_to_model_at <= ?
            """
            params.extend((event_id, cutoff, cutoff, cutoff))
        if source_uri is not None:
            sql += " AND e.source_uri = ?"
            params.append(source_uri)
        sql += " ORDER BY e.available_to_model_at, e.evidence_id"
        rows = self._connection.execute(sql, params).fetchall()
        return [self._evidence_from_row(row) for row in rows]

    def append_relation(self, relation: EvidenceRelationRecord) -> AppendResult:
        existing_row = self._connection.execute(
            "SELECT * FROM evidence_relations WHERE relation_id = ?",
            (relation.relation_id,),
        ).fetchone()
        if existing_row is not None:
            existing = self._relation_from_row(existing_row)
            if existing == relation:
                return AppendResult(relation.relation_id, AppendDisposition.EXISTING_IDENTICAL)
            raise ImmutableConflictError(
                f"relation_id {relation.relation_id!r} already has a different payload"
            )

        source = self._require_evidence(relation.from_evidence_id)
        target = self._require_evidence(relation.to_evidence_id)
        latest_required = max(source.available_to_model_at, target.available_to_model_at)
        if relation.available_to_model_at < latest_required:
            raise PointInTimeViolation(
                "a relation cannot be available before either linked evidence record"
            )

        duplicate = self._connection.execute(
            """
            SELECT relation_id
            FROM evidence_relations
            WHERE from_evidence_id = ?
              AND to_evidence_id = ?
              AND relation_type = ?
            """,
            (
                relation.from_evidence_id,
                relation.to_evidence_id,
                relation.relation_type.value,
            ),
        ).fetchone()
        if duplicate is not None:
            return AppendResult(
                str(duplicate["relation_id"]),
                AppendDisposition.EXISTING_DUPLICATE,
            )

        with self.transaction():
            self._connection.execute(
                """
                INSERT INTO evidence_relations(
                    relation_id, from_evidence_id, to_evidence_id,
                    relation_type, created_at, available_to_model_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    relation.relation_id,
                    relation.from_evidence_id,
                    relation.to_evidence_id,
                    relation.relation_type.value,
                    format_datetime(relation.created_at),
                    format_datetime(relation.available_to_model_at),
                ),
            )
        return AppendResult(relation.relation_id, AppendDisposition.INSERTED)

    def list_relations_as_of(self, as_of) -> list[EvidenceRelationRecord]:
        cutoff = format_datetime(ensure_utc(as_of, "as_of"))
        rows = self._connection.execute(
            """
            SELECT r.*
            FROM evidence_relations AS r
            JOIN evidence AS source ON source.evidence_id = r.from_evidence_id
            JOIN evidence AS target ON target.evidence_id = r.to_evidence_id
            WHERE r.available_to_model_at <= ?
              AND source.available_to_model_at <= ?
              AND target.available_to_model_at <= ?
            ORDER BY r.available_to_model_at, r.relation_id
            """,
            (cutoff, cutoff, cutoff),
        ).fetchall()
        return [self._relation_from_row(row) for row in rows]

    def lineage_as_of(self, evidence_id: str, as_of) -> list[EvidenceRecord]:
        as_of = ensure_utc(as_of, "as_of")
        seed = self.get_evidence(evidence_id, as_of=as_of)
        if seed is None:
            return []
        relations = self.list_relations_as_of(as_of)
        adjacency: dict[str, set[str]] = {}
        for relation in relations:
            adjacency.setdefault(relation.from_evidence_id, set()).add(relation.to_evidence_id)
            adjacency.setdefault(relation.to_evidence_id, set()).add(relation.from_evidence_id)
        seen = {evidence_id}
        pending = [evidence_id]
        while pending:
            current = pending.pop()
            for neighbor in adjacency.get(current, set()):
                if neighbor not in seen:
                    seen.add(neighbor)
                    pending.append(neighbor)
        records = [
            record
            for item_id in seen
            if (record := self.get_evidence(item_id, as_of=as_of)) is not None
        ]
        return sorted(records, key=lambda item: (item.available_to_model_at, item.evidence_id))

    def append_event(self, event: EventRecord) -> AppendResult:
        row = self._connection.execute(
            "SELECT * FROM events WHERE event_id = ?",
            (event.event_id,),
        ).fetchone()
        if row is not None:
            existing = self._event_from_row(row)
            if existing == event:
                return AppendResult(event.event_id, AppendDisposition.EXISTING_IDENTICAL)
            raise ImmutableConflictError(
                f"event_id {event.event_id!r} already has a different payload"
            )
        with self.transaction():
            self._connection.execute(
                """
                INSERT INTO events(
                    event_id, event_type, summary, occurred_at, created_at,
                    available_to_model_at, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.event_id,
                    event.event_type,
                    event.summary,
                    None if event.occurred_at is None else format_datetime(event.occurred_at),
                    format_datetime(event.created_at),
                    format_datetime(event.available_to_model_at),
                    event.metadata_json,
                ),
            )
        return AppendResult(event.event_id, AppendDisposition.INSERTED)

    def attach_evidence(
        self,
        *,
        event_id: str,
        evidence_id: str,
        role: str,
        attached_at,
    ) -> AppendResult:
        role = role.strip()
        if not role:
            raise ValueError("role must not be empty")
        attached_at = ensure_utc(attached_at, "attached_at")
        event = self._require_event(event_id)
        evidence = self._require_evidence(evidence_id)
        if attached_at < max(event.available_to_model_at, evidence.available_to_model_at):
            raise PointInTimeViolation(
                "evidence cannot be attached before both records are available"
            )
        existing = self._connection.execute(
            """
            SELECT attached_at
            FROM event_evidence
            WHERE event_id = ? AND evidence_id = ? AND role = ?
            """,
            (event_id, evidence_id, role),
        ).fetchone()
        if existing is not None:
            if parse_datetime(existing["attached_at"]) == attached_at:
                key = f"{event_id}:{evidence_id}:{role}"
                return AppendResult(key, AppendDisposition.EXISTING_IDENTICAL)
            raise ImmutableConflictError("event evidence attachment is immutable")
        with self.transaction():
            self._connection.execute(
                """
                INSERT INTO event_evidence(event_id, evidence_id, role, attached_at)
                VALUES (?, ?, ?, ?)
                """,
                (event_id, evidence_id, role, format_datetime(attached_at)),
            )
        key = f"{event_id}:{evidence_id}:{role}"
        return AppendResult(key, AppendDisposition.INSERTED)

    def append_causal_edge(self, edge: CausalEdgeRecord) -> AppendResult:
        row = self._connection.execute(
            "SELECT * FROM causal_edges WHERE edge_id = ?",
            (edge.edge_id,),
        ).fetchone()
        if row is not None:
            existing = self._causal_edge_from_row(row)
            if existing == edge:
                return AppendResult(edge.edge_id, AppendDisposition.EXISTING_IDENTICAL)
            raise ImmutableConflictError(
                f"edge_id {edge.edge_id!r} already has a different payload"
            )
        self._ensure_evidence_available(edge.evidence_ids, edge.available_to_model_at)
        with self.transaction():
            self._connection.execute(
                """
                INSERT INTO causal_edges(
                    edge_id, source_node, target_node, sign, lag_min_days,
                    lag_max_days, prior_probability, posterior_probability,
                    mechanism, falsifiers_json, created_at,
                    available_to_model_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    edge.edge_id,
                    edge.source_node,
                    edge.target_node,
                    edge.sign,
                    edge.lag_min_days,
                    edge.lag_max_days,
                    edge.prior_probability,
                    edge.posterior_probability,
                    edge.mechanism,
                    json.dumps(edge.falsifiers, separators=(",", ":")),
                    format_datetime(edge.created_at),
                    format_datetime(edge.available_to_model_at),
                ),
            )
            self._connection.executemany(
                "INSERT INTO causal_edge_evidence(edge_id, evidence_id) VALUES (?, ?)",
                ((edge.edge_id, evidence_id) for evidence_id in edge.evidence_ids),
            )
        return AppendResult(edge.edge_id, AppendDisposition.INSERTED)

    def append_forecast(self, forecast: ForecastRecord) -> AppendResult:
        row = self._connection.execute(
            "SELECT * FROM forecasts WHERE forecast_id = ?",
            (forecast.forecast_id,),
        ).fetchone()
        if row is not None:
            existing = self._forecast_from_row(row)
            if existing == forecast:
                return AppendResult(forecast.forecast_id, AppendDisposition.EXISTING_IDENTICAL)
            raise ImmutableConflictError(
                f"forecast_id {forecast.forecast_id!r} already has a different payload"
            )
        event = self._require_event(forecast.event_id)
        if event.available_to_model_at > forecast.as_of:
            raise PointInTimeViolation("forecast references an event unavailable at its as_of")
        self._ensure_evidence_available(forecast.evidence_ids, forecast.as_of)
        with self.transaction():
            self._connection.execute(
                """
                INSERT INTO forecasts(
                    forecast_id, event_id, horizon, as_of, thesis,
                    outcome_definition, probability, created_at,
                    available_to_model_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    forecast.forecast_id,
                    forecast.event_id,
                    forecast.horizon.value,
                    format_datetime(forecast.as_of),
                    forecast.thesis,
                    forecast.outcome_definition,
                    forecast.probability,
                    format_datetime(forecast.created_at),
                    format_datetime(forecast.available_to_model_at),
                ),
            )
            self._connection.executemany(
                "INSERT INTO forecast_evidence(forecast_id, evidence_id) VALUES (?, ?)",
                ((forecast.forecast_id, evidence_id) for evidence_id in forecast.evidence_ids),
            )
        return AppendResult(forecast.forecast_id, AppendDisposition.INSERTED)

    def append_scenario(self, scenario: ScenarioRecord) -> AppendResult:
        row = self._connection.execute(
            "SELECT * FROM scenarios WHERE scenario_id = ?",
            (scenario.scenario_id,),
        ).fetchone()
        if row is not None:
            existing = self._scenario_from_row(row)
            if existing == scenario:
                return AppendResult(scenario.scenario_id, AppendDisposition.EXISTING_IDENTICAL)
            raise ImmutableConflictError(
                f"scenario_id {scenario.scenario_id!r} already has a different payload"
            )
        forecast = self._require_forecast(scenario.forecast_id)
        if scenario.available_to_model_at < forecast.available_to_model_at:
            raise PointInTimeViolation("scenario cannot predate its forecast")
        self._ensure_evidence_available(scenario.evidence_ids, forecast.as_of)
        with self.transaction():
            self._connection.execute(
                """
                INSERT INTO scenarios(
                    scenario_id, forecast_id, name, probability,
                    assumptions_json, outcomes_json, created_at,
                    available_to_model_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    scenario.scenario_id,
                    scenario.forecast_id,
                    scenario.name,
                    scenario.probability,
                    scenario.assumptions_json,
                    scenario.outcomes_json,
                    format_datetime(scenario.created_at),
                    format_datetime(scenario.available_to_model_at),
                ),
            )
            self._connection.executemany(
                "INSERT INTO scenario_evidence(scenario_id, evidence_id) VALUES (?, ?)",
                ((scenario.scenario_id, evidence_id) for evidence_id in scenario.evidence_ids),
            )
        return AppendResult(scenario.scenario_id, AppendDisposition.INSERTED)

    def list_scenarios(self, forecast_id: str) -> list[ScenarioRecord]:
        rows = self._connection.execute(
            "SELECT * FROM scenarios WHERE forecast_id = ? ORDER BY scenario_id",
            (forecast_id,),
        ).fetchall()
        return [self._scenario_from_row(row) for row in rows]

    def validate_scenario_probabilities(
        self,
        forecast_id: str,
        *,
        tolerance: float = 1e-9,
    ) -> None:
        scenarios = self.list_scenarios(forecast_id)
        if not scenarios:
            raise RepositoryError("forecast has no scenarios")
        total = sum(item.probability for item in scenarios)
        if abs(total - 1.0) > tolerance:
            raise RepositoryError(
                f"scenario probabilities must sum to 1.0; observed {total:.12f}"
            )

    def _require_evidence(self, evidence_id: str) -> EvidenceRecord:
        record = self.get_evidence(evidence_id)
        if record is None:
            raise NotFoundError(f"evidence {evidence_id!r} was not found")
        return record

    def _require_event(self, event_id: str) -> EventRecord:
        row = self._connection.execute(
            "SELECT * FROM events WHERE event_id = ?",
            (event_id,),
        ).fetchone()
        if row is None:
            raise NotFoundError(f"event {event_id!r} was not found")
        return self._event_from_row(row)

    def _require_forecast(self, forecast_id: str) -> ForecastRecord:
        row = self._connection.execute(
            "SELECT * FROM forecasts WHERE forecast_id = ?",
            (forecast_id,),
        ).fetchone()
        if row is None:
            raise NotFoundError(f"forecast {forecast_id!r} was not found")
        return self._forecast_from_row(row)

    def _ensure_evidence_available(self, evidence_ids: Sequence[str], cutoff) -> None:
        cutoff = ensure_utc(cutoff, "cutoff")
        for evidence_id in evidence_ids:
            evidence = self._require_evidence(evidence_id)
            if evidence.available_to_model_at > cutoff:
                raise PointInTimeViolation(
                    f"evidence {evidence_id!r} was unavailable at {format_datetime(cutoff)}"
                )

    def _evidence_from_row(self, row: sqlite3.Row) -> EvidenceRecord:
        return EvidenceRecord(
            evidence_id=row["evidence_id"],
            source_uri=row["source_uri"],
            source_name=row["source_name"],
            title=row["title"],
            body=row["body"],
            kind=EvidenceKind(row["kind"]),
            claim_status=ClaimStatus(row["claim_status"]),
            content_hash=row["content_hash"],
            first_published_at=parse_datetime(row["first_published_at"]),
            last_updated_at=parse_datetime(row["last_updated_at"]),
            retrieved_at=parse_datetime(row["retrieved_at"]),
            available_to_model_at=parse_datetime(row["available_to_model_at"]),
            parent_evidence_id=row["parent_evidence_id"],
            metadata_json=row["metadata_json"],
        )

    def _relation_from_row(self, row: sqlite3.Row) -> EvidenceRelationRecord:
        return EvidenceRelationRecord(
            relation_id=row["relation_id"],
            from_evidence_id=row["from_evidence_id"],
            to_evidence_id=row["to_evidence_id"],
            relation_type=RelationType(row["relation_type"]),
            created_at=parse_datetime(row["created_at"]),
            available_to_model_at=parse_datetime(row["available_to_model_at"]),
        )

    def _event_from_row(self, row: sqlite3.Row) -> EventRecord:
        return EventRecord(
            event_id=row["event_id"],
            event_type=row["event_type"],
            summary=row["summary"],
            occurred_at=None if row["occurred_at"] is None else parse_datetime(row["occurred_at"]),
            created_at=parse_datetime(row["created_at"]),
            available_to_model_at=parse_datetime(row["available_to_model_at"]),
            metadata_json=row["metadata_json"],
        )

    def _causal_edge_from_row(self, row: sqlite3.Row) -> CausalEdgeRecord:
        evidence_rows = self._connection.execute(
            "SELECT evidence_id FROM causal_edge_evidence WHERE edge_id = ? ORDER BY evidence_id",
            (row["edge_id"],),
        ).fetchall()
        return CausalEdgeRecord(
            edge_id=row["edge_id"],
            source_node=row["source_node"],
            target_node=row["target_node"],
            sign=int(row["sign"]),
            lag_min_days=int(row["lag_min_days"]),
            lag_max_days=int(row["lag_max_days"]),
            prior_probability=float(row["prior_probability"]),
            posterior_probability=float(row["posterior_probability"]),
            mechanism=row["mechanism"],
            falsifiers=tuple(json.loads(row["falsifiers_json"])),
            evidence_ids=tuple(item["evidence_id"] for item in evidence_rows),
            created_at=parse_datetime(row["created_at"]),
            available_to_model_at=parse_datetime(row["available_to_model_at"]),
        )

    def _forecast_from_row(self, row: sqlite3.Row) -> ForecastRecord:
        evidence_rows = self._connection.execute(
            "SELECT evidence_id FROM forecast_evidence WHERE forecast_id = ? ORDER BY evidence_id",
            (row["forecast_id"],),
        ).fetchall()
        return ForecastRecord(
            forecast_id=row["forecast_id"],
            event_id=row["event_id"],
            horizon=ForecastHorizon(row["horizon"]),
            as_of=parse_datetime(row["as_of"]),
            thesis=row["thesis"],
            outcome_definition=row["outcome_definition"],
            probability=float(row["probability"]),
            evidence_ids=tuple(item["evidence_id"] for item in evidence_rows),
            created_at=parse_datetime(row["created_at"]),
            available_to_model_at=parse_datetime(row["available_to_model_at"]),
        )

    def _scenario_from_row(self, row: sqlite3.Row) -> ScenarioRecord:
        evidence_rows = self._connection.execute(
            "SELECT evidence_id FROM scenario_evidence WHERE scenario_id = ? ORDER BY evidence_id",
            (row["scenario_id"],),
        ).fetchall()
        return ScenarioRecord(
            scenario_id=row["scenario_id"],
            forecast_id=row["forecast_id"],
            name=row["name"],
            probability=float(row["probability"]),
            assumptions_json=row["assumptions_json"],
            outcomes_json=row["outcomes_json"],
            evidence_ids=tuple(item["evidence_id"] for item in evidence_rows),
            created_at=parse_datetime(row["created_at"]),
            available_to_model_at=parse_datetime(row["available_to_model_at"]),
        )
