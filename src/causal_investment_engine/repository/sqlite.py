from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from math import isclose
from pathlib import Path
import sqlite3
from typing import Iterable, Sequence

from ..contracts import (
    CausalEdge,
    EvidenceRecord,
    EvidenceStatus,
    Event,
    Forecast,
    Horizon,
    LineageRelation,
    Scenario,
    SourceTier,
    assert_scenario_probabilities_sum_to_one,
)
from .errors import (
    ImmutableRecordConflict,
    PointInTimeIntegrityError,
    ReferentialIntegrityError,
)
from .migrations import MIGRATIONS, apply_migrations
from .serialization import (
    decode_datetime,
    decode_optional_datetime,
    decode_string_tuple,
    encode_datetime,
    encode_optional_datetime,
    encode_string_tuple,
    immutable_record_hash,
)


@dataclass(frozen=True, slots=True)
class AppendResult:
    record_id: str
    inserted: bool
    duplicate_of: str | None = None


class SQLiteResearchRepository:
    """Append-only SQLite repository with point-in-time visibility guarantees."""

    def __init__(self, database: str | Path = ":memory:") -> None:
        database_value = str(database)
        if database_value != ":memory:":
            Path(database_value).expanduser().resolve().parent.mkdir(
                parents=True, exist_ok=True
            )
        self._connection = sqlite3.connect(database_value)
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA foreign_keys = ON")
        self._connection.execute("PRAGMA busy_timeout = 5000")
        if database_value != ":memory:":
            self._connection.execute("PRAGMA journal_mode = WAL")
            self._connection.execute("PRAGMA synchronous = NORMAL")
        apply_migrations(self._connection)

    def __enter__(self) -> SQLiteResearchRepository:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()

    def close(self) -> None:
        self._connection.close()

    @property
    def schema_version(self) -> int:
        row = self._connection.execute(
            "SELECT COALESCE(MAX(version), 0) AS version FROM schema_migrations"
        ).fetchone()
        return int(row["version"])

    @property
    def latest_supported_schema_version(self) -> int:
        return max(migration.version for migration in MIGRATIONS)

    @staticmethod
    def _inserted_at() -> str:
        return encode_datetime(datetime.now(timezone.utc))

    @staticmethod
    def _validate_as_of(as_of: datetime | None) -> str | None:
        return None if as_of is None else encode_datetime(as_of)

    def _existing_hash(self, table: str, id_column: str, record_id: str) -> str | None:
        row = self._connection.execute(
            f"SELECT record_hash FROM {table} WHERE {id_column} = ?", (record_id,)
        ).fetchone()
        return None if row is None else str(row["record_hash"])

    @staticmethod
    def _idempotent_or_conflict(
        *, record_id: str, record_hash: str, existing_hash: str | None
    ) -> AppendResult | None:
        if existing_hash is None:
            return None
        if existing_hash == record_hash:
            return AppendResult(record_id=record_id, inserted=False)
        raise ImmutableRecordConflict(
            f"{record_id!r} already exists with a different immutable payload"
        )

    def _visible_evidence_rows(
        self, evidence_ids: Sequence[str], cutoff: datetime
    ) -> dict[str, sqlite3.Row]:
        if not evidence_ids:
            return {}
        placeholders = ",".join("?" for _ in evidence_ids)
        rows = self._connection.execute(
            f"""
            SELECT evidence_id, document_family_id, available_to_model_at
            FROM evidence_records
            WHERE evidence_id IN ({placeholders})
            """,
            tuple(evidence_ids),
        ).fetchall()
        by_id = {str(row["evidence_id"]): row for row in rows}
        missing = [item for item in evidence_ids if item not in by_id]
        if missing:
            raise ReferentialIntegrityError(
                f"unknown evidence IDs: {', '.join(sorted(missing))}"
            )
        cutoff_value = encode_datetime(cutoff)
        future = [
            evidence_id
            for evidence_id, row in by_id.items()
            if str(row["available_to_model_at"]) > cutoff_value
        ]
        if future:
            raise PointInTimeIntegrityError(
                "evidence was unavailable at the information cutoff: "
                + ", ".join(sorted(future))
            )
        return by_id

    def _visible_event_row(self, event_id: str, cutoff: datetime) -> sqlite3.Row:
        row = self._connection.execute(
            "SELECT event_id, available_to_model_at FROM events WHERE event_id = ?",
            (event_id,),
        ).fetchone()
        if row is None:
            raise ReferentialIntegrityError(f"unknown event ID: {event_id}")
        if str(row["available_to_model_at"]) > encode_datetime(cutoff):
            raise PointInTimeIntegrityError(
                f"event {event_id!r} was unavailable at the information cutoff"
            )
        return row

    def append_evidence(self, record: EvidenceRecord) -> AppendResult:
        record_hash = immutable_record_hash(record)
        with self._connection:
            existing = self._existing_hash(
                "evidence_records", "evidence_id", record.evidence_id
            )
            result = self._idempotent_or_conflict(
                record_id=record.evidence_id,
                record_hash=record_hash,
                existing_hash=existing,
            )
            if result is not None:
                return result

            duplicate = self._connection.execute(
                """
                SELECT evidence_id
                FROM evidence_records
                WHERE document_family_id = ? AND content_hash = ?
                """,
                (record.document_family_id, record.content_hash),
            ).fetchone()
            if duplicate is not None:
                canonical_id = str(duplicate["evidence_id"])
                canonical_record = replace(record, evidence_id=canonical_id)
                existing_hash = self._existing_hash(
                    "evidence_records", "evidence_id", canonical_id
                )
                if existing_hash != immutable_record_hash(canonical_record):
                    raise ImmutableRecordConflict(
                        "the same document-family/content hash already exists "
                        "with different provenance or status metadata"
                    )
                return AppendResult(
                    record_id=canonical_id,
                    inserted=False,
                    duplicate_of=canonical_id,
                )

            if record.parent_evidence_id is not None:
                parent = self._connection.execute(
                    """
                    SELECT evidence_id, document_family_id, available_to_model_at
                    FROM evidence_records
                    WHERE evidence_id = ?
                    """,
                    (record.parent_evidence_id,),
                ).fetchone()
                if parent is None:
                    raise ReferentialIntegrityError(
                        f"unknown parent evidence ID: {record.parent_evidence_id}"
                    )
                if str(parent["document_family_id"]) != record.document_family_id:
                    raise ReferentialIntegrityError(
                        "evidence lineage must stay within one document family"
                    )
                if str(parent["available_to_model_at"]) > encode_datetime(
                    record.available_to_model_at
                ):
                    raise PointInTimeIntegrityError(
                        "child evidence cannot precede its parent evidence"
                    )

            self._connection.execute(
                """
                INSERT INTO evidence_records(
                    evidence_id, document_family_id, source_name, source_tier,
                    evidence_status, title, raw_content, content_hash,
                    first_published_at, last_updated_at, retrieved_at,
                    available_to_model_at, canonical_url, provider_record_id,
                    language, metadata_json, record_hash, inserted_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.evidence_id,
                    record.document_family_id,
                    record.source_name,
                    record.source_tier.value,
                    record.evidence_status.value,
                    record.title,
                    record.raw_content,
                    record.content_hash,
                    encode_datetime(record.first_published_at),
                    encode_optional_datetime(record.last_updated_at),
                    encode_datetime(record.retrieved_at),
                    encode_datetime(record.available_to_model_at),
                    record.canonical_url,
                    record.provider_record_id,
                    record.language,
                    record.metadata_json,
                    record_hash,
                    self._inserted_at(),
                ),
            )
            if record.parent_evidence_id is not None:
                assert record.lineage_relation is not None
                self._connection.execute(
                    """
                    INSERT INTO evidence_lineage(
                        child_evidence_id, parent_evidence_id, relation,
                        available_to_model_at
                    ) VALUES (?, ?, ?, ?)
                    """,
                    (
                        record.evidence_id,
                        record.parent_evidence_id,
                        record.lineage_relation.value,
                        encode_datetime(record.available_to_model_at),
                    ),
                )
        return AppendResult(record_id=record.evidence_id, inserted=True)

    def _evidence_from_row(self, row: sqlite3.Row) -> EvidenceRecord:
        lineage = self._connection.execute(
            """
            SELECT parent_evidence_id, relation
            FROM evidence_lineage
            WHERE child_evidence_id = ?
            """,
            (row["evidence_id"],),
        ).fetchone()
        return EvidenceRecord(
            evidence_id=str(row["evidence_id"]),
            document_family_id=str(row["document_family_id"]),
            source_name=str(row["source_name"]),
            source_tier=SourceTier(str(row["source_tier"])),
            evidence_status=EvidenceStatus(str(row["evidence_status"])),
            title=str(row["title"]),
            raw_content=str(row["raw_content"]),
            content_hash=str(row["content_hash"]),
            first_published_at=decode_datetime(str(row["first_published_at"])),
            last_updated_at=decode_optional_datetime(row["last_updated_at"]),
            retrieved_at=decode_datetime(str(row["retrieved_at"])),
            available_to_model_at=decode_datetime(str(row["available_to_model_at"])),
            canonical_url=row["canonical_url"],
            provider_record_id=row["provider_record_id"],
            parent_evidence_id=(
                None if lineage is None else str(lineage["parent_evidence_id"])
            ),
            lineage_relation=(
                None if lineage is None else LineageRelation(str(lineage["relation"]))
            ),
            language=str(row["language"]),
            metadata_json=str(row["metadata_json"]),
        )

    def get_evidence(
        self, evidence_id: str, *, as_of: datetime | None = None
    ) -> EvidenceRecord | None:
        as_of_value = self._validate_as_of(as_of)
        query = "SELECT * FROM evidence_records WHERE evidence_id = ?"
        params: list[object] = [evidence_id]
        if as_of_value is not None:
            query += " AND available_to_model_at <= ?"
            params.append(as_of_value)
        row = self._connection.execute(query, tuple(params)).fetchone()
        return None if row is None else self._evidence_from_row(row)

    def list_evidence(
        self,
        *,
        as_of: datetime | None = None,
        document_family_id: str | None = None,
        evidence_status: EvidenceStatus | None = None,
    ) -> tuple[EvidenceRecord, ...]:
        clauses: list[str] = []
        params: list[object] = []
        as_of_value = self._validate_as_of(as_of)
        if as_of_value is not None:
            clauses.append("available_to_model_at <= ?")
            params.append(as_of_value)
        if document_family_id is not None:
            clauses.append("document_family_id = ?")
            params.append(document_family_id)
        if evidence_status is not None:
            clauses.append("evidence_status = ?")
            params.append(evidence_status.value)
        query = "SELECT * FROM evidence_records"
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY available_to_model_at, evidence_id"
        rows = self._connection.execute(query, tuple(params)).fetchall()
        return tuple(self._evidence_from_row(row) for row in rows)

    def append_event(self, event: Event) -> AppendResult:
        record_hash = immutable_record_hash(event)
        with self._connection:
            existing = self._existing_hash("events", "event_id", event.event_id)
            result = self._idempotent_or_conflict(
                record_id=event.event_id,
                record_hash=record_hash,
                existing_hash=existing,
            )
            if result is not None:
                return result

            self._visible_evidence_rows(event.evidence_ids, event.available_to_model_at)
            if event.parent_event_id is not None:
                self._visible_event_row(event.parent_event_id, event.available_to_model_at)

            self._connection.execute(
                """
                INSERT INTO events(
                    event_id, title, first_published_at, last_updated_at,
                    retrieved_at, available_to_model_at, source_name, source_tier,
                    evidence_status, event_type, summary, entities_json,
                    novelty_score, surprise_score, magnitude_score, confidence,
                    tags_json, record_hash, inserted_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.event_id,
                    event.title,
                    encode_datetime(event.first_published_at),
                    encode_optional_datetime(event.last_updated_at),
                    encode_optional_datetime(event.retrieved_at),
                    encode_datetime(event.available_to_model_at),
                    event.source_name,
                    event.source_tier.value,
                    event.evidence_status.value,
                    event.event_type,
                    event.summary,
                    encode_string_tuple(event.entities),
                    event.novelty_score,
                    event.surprise_score,
                    event.magnitude_score,
                    event.confidence,
                    encode_string_tuple(event.tags),
                    record_hash,
                    self._inserted_at(),
                ),
            )
            self._connection.executemany(
                """
                INSERT INTO event_evidence(event_id, evidence_id, ordinal, linked_at)
                VALUES (?, ?, ?, ?)
                """,
                (
                    (
                        event.event_id,
                        evidence_id,
                        ordinal,
                        encode_datetime(event.available_to_model_at),
                    )
                    for ordinal, evidence_id in enumerate(event.evidence_ids)
                ),
            )
            if event.parent_event_id is not None:
                assert event.lineage_relation is not None
                self._connection.execute(
                    """
                    INSERT INTO event_lineage(
                        child_event_id, parent_event_id, relation,
                        available_to_model_at
                    ) VALUES (?, ?, ?, ?)
                    """,
                    (
                        event.event_id,
                        event.parent_event_id,
                        event.lineage_relation.value,
                        encode_datetime(event.available_to_model_at),
                    ),
                )
        return AppendResult(record_id=event.event_id, inserted=True)

    def _event_from_row(self, row: sqlite3.Row) -> Event:
        evidence_rows = self._connection.execute(
            """
            SELECT evidence_id
            FROM event_evidence
            WHERE event_id = ?
            ORDER BY ordinal
            """,
            (row["event_id"],),
        ).fetchall()
        lineage = self._connection.execute(
            """
            SELECT parent_event_id, relation
            FROM event_lineage
            WHERE child_event_id = ?
            """,
            (row["event_id"],),
        ).fetchone()
        return Event(
            event_id=str(row["event_id"]),
            title=str(row["title"]),
            first_published_at=decode_datetime(str(row["first_published_at"])),
            last_updated_at=decode_optional_datetime(row["last_updated_at"]),
            retrieved_at=decode_optional_datetime(row["retrieved_at"]),
            available_to_model_at=decode_datetime(str(row["available_to_model_at"])),
            source_name=str(row["source_name"]),
            source_tier=SourceTier(str(row["source_tier"])),
            evidence_status=EvidenceStatus(str(row["evidence_status"])),
            event_type=str(row["event_type"]),
            summary=str(row["summary"]),
            entities=decode_string_tuple(str(row["entities_json"])),
            evidence_ids=tuple(str(item["evidence_id"]) for item in evidence_rows),
            novelty_score=float(row["novelty_score"]),
            surprise_score=float(row["surprise_score"]),
            magnitude_score=float(row["magnitude_score"]),
            confidence=float(row["confidence"]),
            parent_event_id=(
                None if lineage is None else str(lineage["parent_event_id"])
            ),
            lineage_relation=(
                None if lineage is None else LineageRelation(str(lineage["relation"]))
            ),
            tags=decode_string_tuple(str(row["tags_json"])),
        )

    def get_event(
        self, event_id: str, *, as_of: datetime | None = None
    ) -> Event | None:
        as_of_value = self._validate_as_of(as_of)
        query = "SELECT * FROM events WHERE event_id = ?"
        params: list[object] = [event_id]
        if as_of_value is not None:
            query += " AND available_to_model_at <= ?"
            params.append(as_of_value)
        row = self._connection.execute(query, tuple(params)).fetchone()
        return None if row is None else self._event_from_row(row)

    def list_events(self, *, as_of: datetime | None = None) -> tuple[Event, ...]:
        as_of_value = self._validate_as_of(as_of)
        query = "SELECT * FROM events"
        params: tuple[object, ...] = ()
        if as_of_value is not None:
            query += " WHERE available_to_model_at <= ?"
            params = (as_of_value,)
        query += " ORDER BY available_to_model_at, event_id"
        rows = self._connection.execute(query, params).fetchall()
        return tuple(self._event_from_row(row) for row in rows)

    def get_event_evidence(
        self, event_id: str, *, as_of: datetime | None = None
    ) -> tuple[EvidenceRecord, ...]:
        event = self.get_event(event_id, as_of=as_of)
        if event is None:
            return ()
        records = [self.get_evidence(item, as_of=as_of) for item in event.evidence_ids]
        return tuple(record for record in records if record is not None)

    def list_event_family(
        self, event_id: str, *, as_of: datetime | None = None
    ) -> tuple[Event, ...]:
        current = self.get_event(event_id, as_of=as_of)
        if current is None:
            return ()
        while current.parent_event_id is not None:
            parent = self.get_event(current.parent_event_id, as_of=as_of)
            if parent is None:
                break
            current = parent
        root = current

        as_of_value = self._validate_as_of(as_of)
        queue = [root.event_id]
        seen: set[str] = set()
        result: list[Event] = []
        while queue:
            next_id = queue.pop(0)
            if next_id in seen:
                continue
            seen.add(next_id)
            event = self.get_event(next_id, as_of=as_of)
            if event is None:
                continue
            result.append(event)
            query = """
                SELECT child_event_id
                FROM event_lineage
                WHERE parent_event_id = ?
            """
            params: list[object] = [next_id]
            if as_of_value is not None:
                query += " AND available_to_model_at <= ?"
                params.append(as_of_value)
            query += " ORDER BY available_to_model_at, child_event_id"
            child_rows = self._connection.execute(query, tuple(params)).fetchall()
            queue.extend(str(row["child_event_id"]) for row in child_rows)
        return tuple(
            sorted(result, key=lambda item: (item.available_to_model_at, item.event_id))
        )

    def append_causal_edge(self, edge: CausalEdge) -> AppendResult:
        record_hash = immutable_record_hash(edge)
        with self._connection:
            existing = self._existing_hash("causal_edges", "edge_id", edge.edge_id)
            result = self._idempotent_or_conflict(
                record_id=edge.edge_id,
                record_hash=record_hash,
                existing_hash=existing,
            )
            if result is not None:
                return result
            self._visible_event_row(edge.event_id, edge.information_cutoff)
            self._visible_evidence_rows(edge.evidence_ids, edge.information_cutoff)
            self._connection.execute(
                """
                INSERT INTO causal_edges(
                    edge_id, event_id, source_node, target_node, sign,
                    lag_min_days, lag_max_days, prior_probability,
                    posterior_probability, strength_mean, strength_std,
                    falsifiers_json, mechanism, generated_at,
                    information_cutoff, model_version, data_snapshot_id,
                    record_hash, inserted_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    edge.edge_id,
                    edge.event_id,
                    edge.source_node,
                    edge.target_node,
                    edge.sign,
                    edge.lag_min_days,
                    edge.lag_max_days,
                    edge.prior_probability,
                    edge.posterior_probability,
                    edge.strength_mean,
                    edge.strength_std,
                    encode_string_tuple(edge.falsifiers),
                    edge.mechanism,
                    encode_datetime(edge.generated_at),
                    encode_datetime(edge.information_cutoff),
                    edge.model_version,
                    edge.data_snapshot_id,
                    record_hash,
                    self._inserted_at(),
                ),
            )
            self._connection.executemany(
                """
                INSERT INTO causal_edge_evidence(edge_id, evidence_id, ordinal)
                VALUES (?, ?, ?)
                """,
                (
                    (edge.edge_id, evidence_id, ordinal)
                    for ordinal, evidence_id in enumerate(edge.evidence_ids)
                ),
            )
        return AppendResult(record_id=edge.edge_id, inserted=True)

    def _edge_from_row(self, row: sqlite3.Row) -> CausalEdge:
        evidence_rows = self._connection.execute(
            """
            SELECT evidence_id FROM causal_edge_evidence
            WHERE edge_id = ? ORDER BY ordinal
            """,
            (row["edge_id"],),
        ).fetchall()
        return CausalEdge(
            edge_id=str(row["edge_id"]),
            event_id=str(row["event_id"]),
            source_node=str(row["source_node"]),
            target_node=str(row["target_node"]),
            sign=int(row["sign"]),
            lag_min_days=int(row["lag_min_days"]),
            lag_max_days=int(row["lag_max_days"]),
            prior_probability=float(row["prior_probability"]),
            posterior_probability=float(row["posterior_probability"]),
            strength_mean=float(row["strength_mean"]),
            strength_std=float(row["strength_std"]),
            evidence_ids=tuple(str(item["evidence_id"]) for item in evidence_rows),
            falsifiers=decode_string_tuple(str(row["falsifiers_json"])),
            mechanism=str(row["mechanism"]),
            generated_at=decode_datetime(str(row["generated_at"])),
            information_cutoff=decode_datetime(str(row["information_cutoff"])),
            model_version=str(row["model_version"]),
            data_snapshot_id=str(row["data_snapshot_id"]),
        )

    def list_causal_edges(
        self, *, event_id: str | None = None, as_of: datetime | None = None
    ) -> tuple[CausalEdge, ...]:
        clauses: list[str] = []
        params: list[object] = []
        if event_id is not None:
            clauses.append("event_id = ?")
            params.append(event_id)
        as_of_value = self._validate_as_of(as_of)
        if as_of_value is not None:
            clauses.append("generated_at <= ?")
            params.append(as_of_value)
        query = "SELECT * FROM causal_edges"
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY generated_at, edge_id"
        rows = self._connection.execute(query, tuple(params)).fetchall()
        return tuple(self._edge_from_row(row) for row in rows)

    def append_scenario_set(
        self, scenarios: Iterable[Scenario]
    ) -> tuple[AppendResult, ...]:
        items = tuple(scenarios)
        assert_scenario_probabilities_sum_to_one(items)
        first = items[0]
        context = {
            (
                item.scenario_set_id,
                item.event_id,
                item.horizon,
                item.generated_at,
                item.information_cutoff,
                item.model_version,
                item.data_snapshot_id,
            )
            for item in items
        }
        if len(context) != 1:
            raise ValueError("all scenarios in a set must share the same context")

        with self._connection:
            existing_rows = self._connection.execute(
                """
                SELECT scenario_id, record_hash
                FROM scenarios
                WHERE scenario_set_id = ?
                """,
                (first.scenario_set_id,),
            ).fetchall()
            if existing_rows:
                existing = {
                    str(row["scenario_id"]): str(row["record_hash"])
                    for row in existing_rows
                }
                incoming = {
                    item.scenario_id: immutable_record_hash(item) for item in items
                }
                if existing == incoming:
                    return tuple(
                        AppendResult(record_id=item.scenario_id, inserted=False)
                        for item in items
                    )
                raise ImmutableRecordConflict(
                    f"scenario set {first.scenario_set_id!r} already exists with a different payload"
                )

            self._visible_event_row(first.event_id, first.information_cutoff)
            for item in items:
                self._visible_evidence_rows(item.evidence_ids, item.information_cutoff)
                record_hash = immutable_record_hash(item)
                self._connection.execute(
                    """
                    INSERT INTO scenarios(
                        scenario_id, scenario_set_id, event_id, horizon, name,
                        probability, ordinal, generated_at, information_cutoff,
                        assumptions_json, model_version, data_snapshot_id,
                        record_hash, inserted_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item.scenario_id,
                        item.scenario_set_id,
                        item.event_id,
                        item.horizon.value,
                        item.name,
                        item.probability,
                        item.ordinal,
                        encode_datetime(item.generated_at),
                        encode_datetime(item.information_cutoff),
                        encode_string_tuple(item.assumptions),
                        item.model_version,
                        item.data_snapshot_id,
                        record_hash,
                        self._inserted_at(),
                    ),
                )
                self._connection.executemany(
                    """
                    INSERT INTO scenario_evidence(scenario_id, evidence_id, ordinal)
                    VALUES (?, ?, ?)
                    """,
                    (
                        (item.scenario_id, evidence_id, ordinal)
                        for ordinal, evidence_id in enumerate(item.evidence_ids)
                    ),
                )
        return tuple(
            AppendResult(record_id=item.scenario_id, inserted=True) for item in items
        )

    def _scenario_from_row(self, row: sqlite3.Row) -> Scenario:
        evidence_rows = self._connection.execute(
            """
            SELECT evidence_id FROM scenario_evidence
            WHERE scenario_id = ? ORDER BY ordinal
            """,
            (row["scenario_id"],),
        ).fetchall()
        return Scenario(
            scenario_id=str(row["scenario_id"]),
            scenario_set_id=str(row["scenario_set_id"]),
            event_id=str(row["event_id"]),
            horizon=Horizon(str(row["horizon"])),
            name=str(row["name"]),
            probability=float(row["probability"]),
            ordinal=int(row["ordinal"]),
            generated_at=decode_datetime(str(row["generated_at"])),
            information_cutoff=decode_datetime(str(row["information_cutoff"])),
            assumptions=decode_string_tuple(str(row["assumptions_json"])),
            evidence_ids=tuple(str(item["evidence_id"]) for item in evidence_rows),
            model_version=str(row["model_version"]),
            data_snapshot_id=str(row["data_snapshot_id"]),
        )

    def list_scenarios(
        self,
        *,
        scenario_set_id: str | None = None,
        event_id: str | None = None,
        as_of: datetime | None = None,
    ) -> tuple[Scenario, ...]:
        clauses: list[str] = []
        params: list[object] = []
        if scenario_set_id is not None:
            clauses.append("scenario_set_id = ?")
            params.append(scenario_set_id)
        if event_id is not None:
            clauses.append("event_id = ?")
            params.append(event_id)
        as_of_value = self._validate_as_of(as_of)
        if as_of_value is not None:
            clauses.append("generated_at <= ?")
            params.append(as_of_value)
        query = "SELECT * FROM scenarios"
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY generated_at, scenario_set_id, ordinal"
        rows = self._connection.execute(query, tuple(params)).fetchall()
        return tuple(self._scenario_from_row(row) for row in rows)

    def append_forecast(self, forecast: Forecast) -> AppendResult:
        record_hash = immutable_record_hash(forecast)
        with self._connection:
            existing = self._existing_hash(
                "forecasts", "forecast_id", forecast.forecast_id
            )
            result = self._idempotent_or_conflict(
                record_id=forecast.forecast_id,
                record_hash=record_hash,
                existing_hash=existing,
            )
            if result is not None:
                return result

            self._visible_event_row(forecast.event_id, forecast.information_cutoff)
            self._visible_evidence_rows(
                forecast.evidence_ids, forecast.information_cutoff
            )
            scenario = self._connection.execute(
                "SELECT * FROM scenarios WHERE scenario_id = ?",
                (forecast.scenario_id,),
            ).fetchone()
            if scenario is None:
                raise ReferentialIntegrityError(
                    f"unknown scenario ID: {forecast.scenario_id}"
                )
            if str(scenario["event_id"]) != forecast.event_id:
                raise ReferentialIntegrityError(
                    "forecast and scenario must reference the same event"
                )
            if str(scenario["horizon"]) != forecast.horizon.value:
                raise ReferentialIntegrityError(
                    "forecast and scenario must use the same horizon"
                )
            if str(scenario["name"]) != forecast.scenario_name or not isclose(
                float(scenario["probability"]),
                forecast.scenario_probability,
                rel_tol=0.0,
                abs_tol=1e-12,
            ):
                raise ReferentialIntegrityError(
                    "forecast scenario name/probability does not match stored scenario"
                )
            if str(scenario["generated_at"]) > encode_datetime(forecast.generated_at):
                raise PointInTimeIntegrityError(
                    "forecast cannot reference a scenario generated in the future"
                )
            if str(scenario["information_cutoff"]) > encode_datetime(
                forecast.information_cutoff
            ):
                raise PointInTimeIntegrityError(
                    "forecast cannot reference a scenario with a later information cutoff"
                )

            self._connection.execute(
                """
                INSERT INTO forecasts(
                    forecast_id, event_id, scenario_id, ticker, horizon,
                    generated_at, information_cutoff, scenario_name,
                    scenario_probability, revenue_delta_low, revenue_delta_high,
                    eps_delta_low, eps_delta_high, fair_value_delta_low,
                    fair_value_delta_high, expected_return_low,
                    expected_return_high, confidence, priced_in_estimate,
                    model_version, data_snapshot_id, record_hash, inserted_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    forecast.forecast_id,
                    forecast.event_id,
                    forecast.scenario_id,
                    forecast.ticker,
                    forecast.horizon.value,
                    encode_datetime(forecast.generated_at),
                    encode_datetime(forecast.information_cutoff),
                    forecast.scenario_name,
                    forecast.scenario_probability,
                    forecast.revenue_delta_pct[0],
                    forecast.revenue_delta_pct[1],
                    forecast.eps_delta_pct[0],
                    forecast.eps_delta_pct[1],
                    forecast.fair_value_delta_pct[0],
                    forecast.fair_value_delta_pct[1],
                    forecast.expected_return_pct[0],
                    forecast.expected_return_pct[1],
                    forecast.confidence,
                    forecast.priced_in_estimate,
                    forecast.model_version,
                    forecast.data_snapshot_id,
                    record_hash,
                    self._inserted_at(),
                ),
            )
            self._connection.executemany(
                """
                INSERT INTO forecast_evidence(forecast_id, evidence_id, ordinal)
                VALUES (?, ?, ?)
                """,
                (
                    (forecast.forecast_id, evidence_id, ordinal)
                    for ordinal, evidence_id in enumerate(forecast.evidence_ids)
                ),
            )
            self._connection.executemany(
                """
                INSERT INTO forecast_monitoring_triggers(
                    forecast_id, ordinal, trigger_text
                ) VALUES (?, ?, ?)
                """,
                (
                    (forecast.forecast_id, ordinal, trigger)
                    for ordinal, trigger in enumerate(forecast.monitoring_triggers)
                ),
            )
        return AppendResult(record_id=forecast.forecast_id, inserted=True)

    def _forecast_from_row(self, row: sqlite3.Row) -> Forecast:
        evidence_rows = self._connection.execute(
            """
            SELECT evidence_id FROM forecast_evidence
            WHERE forecast_id = ? ORDER BY ordinal
            """,
            (row["forecast_id"],),
        ).fetchall()
        trigger_rows = self._connection.execute(
            """
            SELECT trigger_text FROM forecast_monitoring_triggers
            WHERE forecast_id = ? ORDER BY ordinal
            """,
            (row["forecast_id"],),
        ).fetchall()
        return Forecast(
            forecast_id=str(row["forecast_id"]),
            event_id=str(row["event_id"]),
            scenario_id=str(row["scenario_id"]),
            ticker=str(row["ticker"]),
            horizon=Horizon(str(row["horizon"])),
            generated_at=decode_datetime(str(row["generated_at"])),
            information_cutoff=decode_datetime(str(row["information_cutoff"])),
            scenario_name=str(row["scenario_name"]),
            scenario_probability=float(row["scenario_probability"]),
            revenue_delta_pct=(
                float(row["revenue_delta_low"]),
                float(row["revenue_delta_high"]),
            ),
            eps_delta_pct=(
                float(row["eps_delta_low"]),
                float(row["eps_delta_high"]),
            ),
            fair_value_delta_pct=(
                float(row["fair_value_delta_low"]),
                float(row["fair_value_delta_high"]),
            ),
            expected_return_pct=(
                float(row["expected_return_low"]),
                float(row["expected_return_high"]),
            ),
            confidence=float(row["confidence"]),
            priced_in_estimate=float(row["priced_in_estimate"]),
            evidence_ids=tuple(str(item["evidence_id"]) for item in evidence_rows),
            monitoring_triggers=tuple(
                str(item["trigger_text"]) for item in trigger_rows
            ),
            model_version=str(row["model_version"]),
            data_snapshot_id=str(row["data_snapshot_id"]),
        )

    def list_forecasts(
        self,
        *,
        event_id: str | None = None,
        ticker: str | None = None,
        as_of: datetime | None = None,
    ) -> tuple[Forecast, ...]:
        clauses: list[str] = []
        params: list[object] = []
        if event_id is not None:
            clauses.append("event_id = ?")
            params.append(event_id)
        if ticker is not None:
            clauses.append("ticker = ?")
            params.append(ticker)
        as_of_value = self._validate_as_of(as_of)
        if as_of_value is not None:
            clauses.append("generated_at <= ?")
            params.append(as_of_value)
        query = "SELECT * FROM forecasts"
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY generated_at, forecast_id"
        rows = self._connection.execute(query, tuple(params)).fetchall()
        return tuple(self._forecast_from_row(row) for row in rows)
