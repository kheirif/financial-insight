from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import json
from math import isclose
from pathlib import Path
import sqlite3
from typing import Iterable, Iterator, Sequence

from ..article_families import (
    ArticleFamily,
    ArticleRelationship,
    ArticleRelationshipRetraction,
    ArticleRelationType,
    _derive_article_families,
)
from ..claims import EvidenceSpan, StructuredClaim
from ..assemblies import EventAssembly
from ..graph import TemporalGraphSnapshot, validate_temporal_graph
from ..entities import ClaimMention, EntityDefinition, EntityType, MentionStatus
from ..extraction import ExtractionAbstention, ExtractionRun
from ..reviews import ResearchReview, ReviewDecision, ReviewRole, ReviewTargetType
from ..contracts import (
    CausalEdge,
    EvidenceRecord,
    EvidenceStatus,
    Event,
    Forecast,
    Horizon,
    IngestionEnvelope,
    LicenseClass,
    LineageRelation,
    Scenario,
    SourceDefinition,
    SourceTier,
    SourceType,
    SourceUse,
    _contract_datetime_utc,
    _require_text,
    assert_scenario_probabilities_sum_to_one,
)
from .errors import (
    ImmutableRecordConflict,
    IngestionPolicyError,
    PointInTimeIntegrityError,
    ReferentialIntegrityError,
)
from .migrations import MIGRATIONS, apply_migrations
from .serialization import (
    canonical_record_json,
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

    @contextmanager
    def _write_transaction(self) -> Iterator[None]:
        if not self._connection.in_transaction:
            # Acquire the writer lock before checking IDs or the current tail,
            # so concurrent retries and revisions see the committed winner.
            with self._connection:
                self._connection.execute("BEGIN IMMEDIATE")
                yield
            return

        # Nested appends must not commit or discard a caller's pending work.
        self._connection.execute("SAVEPOINT append_record")
        try:
            yield
            self._connection.execute("RELEASE SAVEPOINT append_record")
        except BaseException:
            if self._connection.in_transaction:
                self._connection.execute("ROLLBACK TO SAVEPOINT append_record")
                self._connection.execute("RELEASE SAVEPOINT append_record")
            raise

    def append_source_definition(self, record: SourceDefinition) -> AppendResult:
        """Append a root or a revision of the latest version of one source.

        Exact retries preserve their IDs, including retries of superseded
        versions. Effective dates are declarations; ingestion eligibility is
        checked separately from the registry's knowledge-time ordering.
        """
        if not isinstance(record, SourceDefinition):
            raise ValueError("record must be a SourceDefinition")
        record_hash = immutable_record_hash(record)
        with self._write_transaction():
            result = self._idempotent_or_conflict(
                record_id=record.source_version_id,
                record_hash=record_hash,
                existing_hash=self._existing_hash(
                    "source_definitions", "source_version_id", record.source_version_id
                ),
            )
            if result is not None:
                return result

            parent_id = record.supersedes_source_version_id
            if parent_id is None:
                existing_source = self._connection.execute(
                    "SELECT 1 FROM source_definitions WHERE source_id = ?",
                    (record.source_id,),
                ).fetchone()
                if existing_source is not None:
                    raise ImmutableRecordConflict(
                        "an existing source requires a supersession of its latest version"
                    )
            else:
                parent = self._connection.execute(
                    """
                    SELECT source_id, retrieved_at, available_to_model_at
                    FROM source_definitions WHERE source_version_id = ?
                    """,
                    (parent_id,),
                ).fetchone()
                if parent is None:
                    raise ReferentialIntegrityError(
                        f"unknown parent source version ID: {parent_id}"
                    )
                if str(parent["source_id"]) != record.source_id:
                    raise ReferentialIntegrityError(
                        "source supersession must stay within one source"
                    )
                if str(parent["retrieved_at"]) > encode_datetime(record.retrieved_at):
                    raise PointInTimeIntegrityError(
                        "source retrieved_at cannot precede its parent version"
                    )
                if str(parent["available_to_model_at"]) > encode_datetime(
                    record.available_to_model_at
                ):
                    raise PointInTimeIntegrityError(
                        "source available_to_model_at cannot precede its parent version"
                    )
                successor = self._connection.execute(
                    """
                    SELECT 1 FROM source_definitions
                    WHERE supersedes_source_version_id = ?
                    """,
                    (parent_id,),
                ).fetchone()
                if successor is not None:
                    raise ImmutableRecordConflict(
                        "source revisions must supersede the latest version"
                    )

            self._connection.execute(
                """
                INSERT INTO source_definitions(
                    source_id, source_version_id, source_name, source_tier,
                    source_type, is_primary, license_class, allowed_uses_json,
                    license_reference, redistribution_constraints, cadence,
                    active_from, retrieved_at, available_to_model_at, enabled,
                    canonical_domain, provider, active_until,
                    supersedes_source_version_id, record_hash, inserted_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.source_id,
                    record.source_version_id,
                    record.source_name,
                    record.source_tier.value,
                    record.source_type.value,
                    int(record.is_primary),
                    record.license_class.value,
                    encode_string_tuple(tuple(use.value for use in record.allowed_uses)),
                    record.license_reference,
                    record.redistribution_constraints,
                    record.cadence,
                    encode_datetime(record.active_from),
                    encode_datetime(record.retrieved_at),
                    encode_datetime(record.available_to_model_at),
                    int(record.enabled),
                    record.canonical_domain,
                    record.provider,
                    encode_optional_datetime(record.active_until),
                    parent_id,
                    record_hash,
                    self._inserted_at(),
                ),
            )
        return AppendResult(record_id=record.source_version_id, inserted=True)

    @staticmethod
    def _source_definition_from_row(row: sqlite3.Row) -> SourceDefinition:
        return SourceDefinition(
            source_id=str(row["source_id"]),
            source_version_id=str(row["source_version_id"]),
            source_name=str(row["source_name"]),
            source_tier=SourceTier(str(row["source_tier"])),
            source_type=SourceType(str(row["source_type"])),
            is_primary=bool(row["is_primary"]),
            license_class=LicenseClass(str(row["license_class"])),
            allowed_uses=tuple(
                SourceUse(value) for value in decode_string_tuple(row["allowed_uses_json"])
            ),
            license_reference=str(row["license_reference"]),
            redistribution_constraints=str(row["redistribution_constraints"]),
            cadence=str(row["cadence"]),
            active_from=decode_datetime(str(row["active_from"])),
            retrieved_at=decode_datetime(str(row["retrieved_at"])),
            available_to_model_at=decode_datetime(str(row["available_to_model_at"])),
            enabled=bool(row["enabled"]),
            canonical_domain=row["canonical_domain"],
            provider=row["provider"],
            active_until=decode_optional_datetime(row["active_until"]),
            supersedes_source_version_id=row["supersedes_source_version_id"],
        )

    def _validate_source_query(
        self, name: str, identifier: str, as_of: datetime | None
    ) -> str | None:
        if not isinstance(identifier, str) or not identifier.strip():
            raise ValueError(f"{name} must be a non-empty string")
        if as_of is not None and not isinstance(as_of, datetime):
            raise ValueError("as_of must be a timezone-aware datetime")
        return self._validate_as_of(as_of)

    def get_source_definition(
        self, source_id: str, *, as_of: datetime | None = None
    ) -> SourceDefinition | None:
        """Return the latest known policy, including disabled or inactive ones.

        Visibility is inclusive on model availability. A future supersession
        must not hide a visible parent; equal timestamps are ordered by lineage.
        No active-date or permitted-use check is performed here.
        """
        cutoff = self._validate_source_query("source_id", source_id, as_of)
        query = "SELECT s.* FROM source_definitions AS s WHERE s.source_id = ?"
        params: list[object] = [source_id]
        if cutoff is not None:
            query += " AND s.available_to_model_at <= ?"
            params.append(cutoff)
        query += """
            AND NOT EXISTS (
                SELECT 1 FROM source_definitions AS child
                WHERE child.supersedes_source_version_id = s.source_version_id
            """
        if cutoff is not None:
            query += " AND child.available_to_model_at <= ?"
            params.append(cutoff)
        query += ")"
        row = self._connection.execute(query, tuple(params)).fetchone()
        return None if row is None else self._source_definition_from_row(row)

    def get_source_version(
        self, source_version_id: str, *, as_of: datetime | None = None
    ) -> SourceDefinition | None:
        """Return an exact policy version if it was available at the cutoff."""
        cutoff = self._validate_source_query("source_version_id", source_version_id, as_of)
        query = "SELECT * FROM source_definitions WHERE source_version_id = ?"
        params: list[object] = [source_version_id]
        if cutoff is not None:
            query += " AND available_to_model_at <= ?"
            params.append(cutoff)
        row = self._connection.execute(query, tuple(params)).fetchone()
        return None if row is None else self._source_definition_from_row(row)

    def list_source_definitions(
        self, source_id: str, *, as_of: datetime | None = None
    ) -> tuple[SourceDefinition, ...]:
        """Return visible versions in root-to-tail lineage order."""
        cutoff = self._validate_source_query("source_id", source_id, as_of)
        query = """
            WITH RECURSIVE history(source_version_id, depth) AS (
                SELECT source_version_id, 0 FROM source_definitions
                WHERE source_id = ? AND supersedes_source_version_id IS NULL
                UNION ALL
                SELECT child.source_version_id, history.depth + 1
                FROM source_definitions AS child
                JOIN history
                    ON child.supersedes_source_version_id = history.source_version_id
                WHERE child.source_id = ?
            )
            SELECT s.* FROM history
            JOIN source_definitions AS s ON s.source_version_id = history.source_version_id
        """
        params: list[object] = [source_id, source_id]
        if cutoff is not None:
            query += " WHERE s.available_to_model_at <= ?"
            params.append(cutoff)
        query += " ORDER BY history.depth"
        return tuple(
            self._source_definition_from_row(row)
            for row in self._connection.execute(query, tuple(params)).fetchall()
        )

    def _ingestion_source(self, envelope: IngestionEnvelope) -> SourceDefinition:
        source = self.get_source_version(envelope.source_version_id)
        if source is None or source.source_id != envelope.source_id:
            raise ReferentialIntegrityError(
                "ingestion requires a registered policy version for the stated source"
            )
        if source.available_to_model_at > envelope.retrieved_at:
            raise PointInTimeIntegrityError(
                "source policy was unavailable when the content was retrieved"
            )
        for instant in (envelope.retrieved_at, envelope.available_to_model_at):
            latest = self.get_source_definition(envelope.source_id, as_of=instant)
            if latest is None or latest.source_version_id != source.source_version_id:
                raise IngestionPolicyError(
                    "pinned policy must be latest at retrieval and model availability"
                )
            if not source.enabled:
                raise IngestionPolicyError("source is disabled")
            if instant < source.active_from or (
                source.active_until is not None and instant >= source.active_until
            ):
                raise IngestionPolicyError(
                    "retrieval and model availability must lie within the source active window"
                )
        if not set(envelope.requested_uses).issubset(source.allowed_uses):
            raise IngestionPolicyError("source policy does not allow every requested use")
        return source

    def _validate_ingestion_lineage(self, envelope: IngestionEnvelope) -> None:
        if envelope.parent_evidence_id is not None:
            parent = self.get_evidence(envelope.parent_evidence_id)
            if parent is None or parent.document_family_id != envelope.document_family_id:
                raise ReferentialIntegrityError(
                    "ingestion parent must be canonical evidence in the same document family"
                )
            parent_envelope = self.get_ingestion_envelope(parent.evidence_id)
            if parent_envelope is None:
                raise ImmutableRecordConflict(
                    "legacy evidence cannot acquire ingestion provenance retroactively"
                )
            if parent_envelope.source_id != envelope.source_id:
                raise ReferentialIntegrityError("ingestion lineage must stay within one source")
            if parent.retrieved_at > envelope.retrieved_at or (
                parent.available_to_model_at > envelope.available_to_model_at
            ):
                raise PointInTimeIntegrityError(
                    "ingested evidence cannot precede its parent's retrieval or availability"
                )

        family = self._connection.execute(
            """
            SELECT i.source_id FROM evidence_records AS e
            LEFT JOIN ingestion_records AS i
                ON i.requested_evidence_id = e.evidence_id
                AND i.canonical_evidence_id = e.evidence_id
            WHERE e.document_family_id = ?
            """,
            (envelope.document_family_id,),
        ).fetchall()
        if any(row["source_id"] is None for row in family):
            raise ImmutableRecordConflict(
                "legacy document families cannot acquire ingestion provenance retroactively"
            )
        if any(str(row["source_id"]) != envelope.source_id for row in family):
            raise ReferentialIntegrityError("a document family must belong to one source")
        if family and envelope.parent_evidence_id is None:
            raise ImmutableRecordConflict(
                "changed content in an existing document family requires an explicit parent"
            )

    def append_ingestion(self, envelope: IngestionEnvelope) -> AppendResult:
        """Atomically check source policy, append evidence, and retain provenance.

        Every accepted input ID, including duplicate aliases, is immutable.
        Exact retries return the previous result without a new permission grant.
        New inputs require one policy valid at retrieval and model availability.
        """
        if not isinstance(envelope, IngestionEnvelope):
            raise ValueError("envelope must be an IngestionEnvelope")
        envelope_hash = immutable_record_hash(envelope)
        with self._write_transaction():
            prior = self._connection.execute(
                """
                SELECT canonical_evidence_id, envelope_hash FROM ingestion_records
                WHERE requested_evidence_id = ?
                """,
                (envelope.evidence_id,),
            ).fetchone()
            if prior is not None:
                if str(prior["envelope_hash"]) != envelope_hash:
                    raise ImmutableRecordConflict(
                        "ingestion evidence ID already has a different immutable envelope"
                    )
                canonical_id = str(prior["canonical_evidence_id"])
                return AppendResult(
                    record_id=canonical_id,
                    inserted=False,
                    duplicate_of=(
                        canonical_id if canonical_id != envelope.evidence_id else None
                    ),
                )

            source = self._ingestion_source(envelope)
            if self.get_evidence(envelope.evidence_id) is not None:
                raise ImmutableRecordConflict(
                    "existing evidence cannot acquire ingestion provenance retroactively"
                )
            content_hash = EvidenceRecord.sha256(envelope.raw_content)
            duplicate = self._connection.execute(
                """
                SELECT evidence_id FROM evidence_records
                WHERE document_family_id = ? AND content_hash = ?
                """,
                (envelope.document_family_id, content_hash),
            ).fetchone()
            if duplicate is not None:
                canonical_id = str(duplicate["evidence_id"])
                canonical = self.get_ingestion_envelope(canonical_id)
                if canonical is None or replace(
                    canonical, evidence_id=envelope.evidence_id
                ) != envelope:
                    raise ImmutableRecordConflict(
                        "the same document-family/content hash has different ingestion provenance"
                    )
            else:
                self._validate_ingestion_lineage(envelope)

            evidence = EvidenceRecord(
                evidence_id=envelope.evidence_id,
                document_family_id=envelope.document_family_id,
                source_name=source.source_name,
                source_tier=source.source_tier,
                evidence_status=envelope.evidence_status,
                title=envelope.title,
                raw_content=envelope.raw_content,
                content_hash=content_hash,
                first_published_at=envelope.first_published_at,
                last_updated_at=envelope.last_updated_at,
                retrieved_at=envelope.retrieved_at,
                available_to_model_at=envelope.available_to_model_at,
                canonical_url=envelope.canonical_url,
                provider_record_id=envelope.provider_record_id,
                parent_evidence_id=envelope.parent_evidence_id,
                lineage_relation=envelope.lineage_relation,
                language=envelope.language,
                metadata_json=envelope.metadata_json,
            )
            result = self.append_evidence(evidence)
            self._connection.execute(
                """
                INSERT INTO ingestion_records(
                    requested_evidence_id, canonical_evidence_id,
                    source_id, source_version_id, adapter_name, adapter_version,
                    requested_uses_json, envelope_hash, inserted_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    envelope.evidence_id,
                    result.record_id,
                    envelope.source_id,
                    envelope.source_version_id,
                    envelope.adapter_name,
                    envelope.adapter_version,
                    encode_string_tuple(tuple(use.value for use in envelope.requested_uses)),
                    envelope_hash,
                    self._inserted_at(),
                ),
            )
            return result

    def get_ingestion_envelope(
        self, requested_evidence_id: str, *, as_of: datetime | None = None
    ) -> IngestionEnvelope | None:
        """Reconstruct an accepted input, including its original duplicate alias.

        Visibility follows the canonical evidence's model availability. Legacy
        evidence without an ingestion record returns None.
        """
        cutoff = self._validate_source_query(
            "requested_evidence_id", requested_evidence_id, as_of
        )
        query = """
            SELECT i.* FROM ingestion_records AS i
            JOIN evidence_records AS e ON e.evidence_id = i.canonical_evidence_id
            WHERE i.requested_evidence_id = ?
        """
        params: list[object] = [requested_evidence_id]
        if cutoff is not None:
            query += " AND e.available_to_model_at <= ?"
            params.append(cutoff)
        row = self._connection.execute(query, tuple(params)).fetchone()
        if row is None:
            return None
        evidence = self.get_evidence(str(row["canonical_evidence_id"]))
        assert evidence is not None
        envelope = IngestionEnvelope(
            evidence_id=requested_evidence_id,
            source_id=str(row["source_id"]),
            source_version_id=str(row["source_version_id"]),
            document_family_id=evidence.document_family_id,
            evidence_status=evidence.evidence_status,
            title=evidence.title,
            raw_content=evidence.raw_content,
            first_published_at=evidence.first_published_at,
            last_updated_at=evidence.last_updated_at,
            retrieved_at=evidence.retrieved_at,
            available_to_model_at=evidence.available_to_model_at,
            adapter_name=str(row["adapter_name"]),
            adapter_version=str(row["adapter_version"]),
            requested_uses=tuple(
                SourceUse(value) for value in decode_string_tuple(row["requested_uses_json"])
            ),
            canonical_url=evidence.canonical_url,
            provider_record_id=evidence.provider_record_id,
            parent_evidence_id=evidence.parent_evidence_id,
            lineage_relation=evidence.lineage_relation,
            language=evidence.language,
            metadata_json=evidence.metadata_json,
        )
        if immutable_record_hash(envelope) != str(row["envelope_hash"]):
            raise ImmutableRecordConflict("stored ingestion provenance does not match its evidence")
        return envelope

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
        with self._write_transaction():
            # Aliases reserve IDs even on a dedupe path that returns without
            # reaching the database insertion guards.
            alias = self._connection.execute(
                """
                SELECT 1 FROM ingestion_records
                WHERE requested_evidence_id = ? AND canonical_evidence_id <> ?
                """,
                (record.evidence_id, record.evidence_id),
            ).fetchone()
            if alias is not None:
                raise ImmutableRecordConflict(
                    "evidence ID is already bound to a canonical ingestion duplicate"
                )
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

    def append_article_relationship(self, record: ArticleRelationship) -> AppendResult:
        """Record dependence without merging evidence or granting source uses."""
        if not isinstance(record, ArticleRelationship):
            raise ValueError("record must be an ArticleRelationship")
        record_hash = immutable_record_hash(record)
        with self._write_transaction():
            result = self._idempotent_or_conflict(
                record_id=record.relationship_id,
                record_hash=record_hash,
                existing_hash=self._existing_hash(
                    "article_relationships", "relationship_id", record.relationship_id
                ),
            )
            if result is not None:
                return result
            evidence_ids = {record.evidence_id, record.related_evidence_id}
            if record.basis_evidence_id is not None:
                evidence_ids.add(record.basis_evidence_id)
            self._visible_evidence_rows(tuple(sorted(evidence_ids)), record.observed_at)
            if record.relation_type is ArticleRelationType.EXACT_COPY:
                rows = self._connection.execute(
                    "SELECT raw_content, content_hash FROM evidence_records "
                    "WHERE evidence_id IN (?, ?)",
                    (record.evidence_id, record.related_evidence_id),
                ).fetchall()
                if tuple(rows[0]) != tuple(rows[1]):
                    raise ValueError("exact_copy requires identical content and hashes")
            self._connection.execute(
                """
                INSERT INTO article_relationships (
                    relationship_id, evidence_id, related_evidence_id, relation_type,
                    observed_at, available_to_model_at, method, method_version,
                    basis_evidence_id, record_hash, inserted_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.relationship_id, record.evidence_id,
                    record.related_evidence_id, record.relation_type.value,
                    encode_datetime(record.observed_at),
                    encode_datetime(record.available_to_model_at),
                    record.method, record.method_version, record.basis_evidence_id,
                    record_hash, self._inserted_at(),
                ),
            )
        return AppendResult(record_id=record.relationship_id, inserted=True)

    def append_article_relationships(
        self, records: tuple[ArticleRelationship, ...]
    ) -> tuple[AppendResult, ...]:
        """Append an entire proposed batch or roll it back on any conflict."""
        if not isinstance(records, tuple):
            raise ValueError("records must be a tuple of ArticleRelationship values")
        with self._write_transaction():
            return tuple(self.append_article_relationship(record) for record in records)

    def append_article_relationship_retraction(
        self, record: ArticleRelationshipRetraction
    ) -> AppendResult:
        """Withdraw a relationship only from the retraction's availability time."""
        if not isinstance(record, ArticleRelationshipRetraction):
            raise ValueError("record must be an ArticleRelationshipRetraction")
        record_hash = immutable_record_hash(record)
        with self._write_transaction():
            result = self._idempotent_or_conflict(
                record_id=record.retraction_id,
                record_hash=record_hash,
                existing_hash=self._existing_hash(
                    "article_relationship_retractions", "retraction_id",
                    record.retraction_id,
                ),
            )
            if result is not None:
                return result
            parent = self.get_article_relationship(record.relationship_id)
            if parent is None:
                raise ReferentialIntegrityError("unknown article relationship ID")
            if parent.available_to_model_at > record.observed_at:
                raise PointInTimeIntegrityError(
                    "retraction cannot precede its relationship availability"
                )
            self._visible_evidence_rows((record.basis_evidence_id,), record.observed_at)
            if self.list_article_relationship_retractions(
                relationship_id=record.relationship_id
            ):
                raise ImmutableRecordConflict("article relationship is already retracted")
            self._connection.execute(
                """
                INSERT INTO article_relationship_retractions (
                    retraction_id, relationship_id, observed_at, available_to_model_at,
                    reason, method, method_version, basis_evidence_id, record_hash,
                    inserted_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.retraction_id, record.relationship_id,
                    encode_datetime(record.observed_at),
                    encode_datetime(record.available_to_model_at), record.reason,
                    record.method, record.method_version, record.basis_evidence_id,
                    record_hash, self._inserted_at(),
                ),
            )
        return AppendResult(record_id=record.retraction_id, inserted=True)

    @staticmethod
    def _article_relationship_from_row(row: sqlite3.Row) -> ArticleRelationship:
        return ArticleRelationship(
            relationship_id=row["relationship_id"], evidence_id=row["evidence_id"],
            related_evidence_id=row["related_evidence_id"],
            relation_type=ArticleRelationType(row["relation_type"]),
            observed_at=decode_datetime(row["observed_at"]),
            available_to_model_at=decode_datetime(row["available_to_model_at"]),
            method=row["method"], method_version=row["method_version"],
            basis_evidence_id=row["basis_evidence_id"],
        )

    @staticmethod
    def _article_cutoff(as_of: datetime | None) -> str | None:
        return None if as_of is None else encode_datetime(
            _contract_datetime_utc("as_of", as_of)
        )

    def get_article_relationship(
        self, relationship_id: str, *, as_of: datetime | None = None
    ) -> ArticleRelationship | None:
        """Read the immutable assertion, including one later retracted."""
        _require_text("relationship_id", relationship_id)
        cutoff = self._article_cutoff(as_of)
        query = "SELECT * FROM article_relationships WHERE relationship_id = ?"
        params: list[object] = [relationship_id]
        if cutoff is not None:
            query += " AND available_to_model_at <= ?"
            params.append(cutoff)
        row = self._connection.execute(query, params).fetchone()
        return None if row is None else self._article_relationship_from_row(row)

    def list_article_relationships(
        self, *, as_of: datetime | None = None, active_only: bool = False,
        relation_type: ArticleRelationType | None = None,
    ) -> tuple[ArticleRelationship, ...]:
        cutoff = self._article_cutoff(as_of)
        if not isinstance(active_only, bool):
            raise ValueError("active_only must be a bool")
        if relation_type is not None and not isinstance(relation_type, ArticleRelationType):
            raise ValueError("relation_type must be an ArticleRelationType")
        clauses: list[str] = []
        params: list[object] = []
        if cutoff is not None:
            clauses.append("a.available_to_model_at <= ?")
            params.append(cutoff)
        if relation_type is not None:
            clauses.append("a.relation_type = ?")
            params.append(relation_type.value)
        if active_only:
            retraction_cutoff = ""
            if cutoff is not None:
                retraction_cutoff = " AND r.available_to_model_at <= ?"
                params.append(cutoff)
            clauses.append(
                "NOT EXISTS (SELECT 1 FROM article_relationship_retractions AS r "
                "WHERE r.relationship_id = a.relationship_id" + retraction_cutoff + ")"
            )
        query = "SELECT a.* FROM article_relationships AS a"
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY a.available_to_model_at, a.relationship_id"
        return tuple(self._article_relationship_from_row(row) for row in
                     self._connection.execute(query, params).fetchall())

    def list_article_relationship_retractions(
        self, *, relationship_id: str | None = None, as_of: datetime | None = None,
    ) -> tuple[ArticleRelationshipRetraction, ...]:
        cutoff = self._article_cutoff(as_of)
        clauses: list[str] = []
        params: list[object] = []
        if relationship_id is not None:
            _require_text("relationship_id", relationship_id)
            clauses.append("relationship_id = ?")
            params.append(relationship_id)
        if cutoff is not None:
            clauses.append("available_to_model_at <= ?")
            params.append(cutoff)
        query = "SELECT * FROM article_relationship_retractions"
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY available_to_model_at, retraction_id"
        return tuple(
            ArticleRelationshipRetraction(
                retraction_id=row["retraction_id"], relationship_id=row["relationship_id"],
                observed_at=decode_datetime(row["observed_at"]),
                available_to_model_at=decode_datetime(row["available_to_model_at"]),
                reason=row["reason"], method=row["method"], method_version=row["method_version"],
                basis_evidence_id=row["basis_evidence_id"],
            )
            for row in self._connection.execute(query, params).fetchall()
        )

    @contextmanager
    def _read_snapshot(self) -> Iterator[None]:
        if self._connection.in_transaction:
            yield
        else:
            with self._connection:
                self._connection.execute("BEGIN")
                yield

    def list_article_families(
        self, *, as_of: datetime, relation_type: ArticleRelationType | None = None,
    ) -> tuple[ArticleFamily, ...]:
        """Derive visible connected components, including singleton evidence.

        No persistent family ID, transitive origin, or independent corroboration
        is inferred. Node and link reads share a database snapshot.
        """
        cutoff = _contract_datetime_utc("as_of", as_of)
        with self._read_snapshot():
            evidence_ids = tuple(row[0] for row in self._connection.execute(
                "SELECT evidence_id FROM evidence_records "
                "WHERE available_to_model_at <= ? ORDER BY evidence_id",
                (encode_datetime(cutoff),),
            ).fetchall())
            relationships = self.list_article_relationships(
                as_of=cutoff, active_only=True, relation_type=relation_type
            )
            return _derive_article_families(evidence_ids, relationships, as_of=cutoff)

    def _review_target_at(
        self, target_type: ReviewTargetType, target_id: str, cutoff: datetime
    ) -> None:
        if target_type is ReviewTargetType.CLAIM:
            target = self.get_claim(target_id)
            available = None if target is None else target.available_to_model_at
        elif target_type is ReviewTargetType.MENTION:
            target = self.get_claim_mention(target_id)
            available = None if target is None else target.available_to_model_at
        else:
            row = self._connection.execute(
                "SELECT * FROM causal_edges WHERE edge_id = ?", (target_id,)
            ).fetchone()
            if row is None:
                available = None
            else:
                edge = self._edge_from_row(row)
                if immutable_record_hash(edge) != row["record_hash"]:
                    raise ImmutableRecordConflict("stored causal edge does not match its immutable hash")
                available = edge.generated_at
        if available is None:
            raise ReferentialIntegrityError("unknown review target")
        if available > cutoff:
            raise PointInTimeIntegrityError("review target was unavailable at the information cutoff")

    def append_review(self, record: ResearchReview) -> AppendResult:
        """Append a supplied review decision without changing or promoting its target."""
        if not isinstance(record, ResearchReview):
            raise ValueError("record must be a ResearchReview")
        record_hash = immutable_record_hash(record)
        with self._write_transaction():
            existing = self.get_review(record.review_id)
            result = self._idempotent_or_conflict(
                record_id=record.review_id, record_hash=record_hash,
                existing_hash=None if existing is None else immutable_record_hash(existing),
            )
            if result is not None:
                return result
            self._review_target_at(record.target_type, record.target_id, record.information_cutoff)
            self._entity_evidence_at(record.evidence_ids, record.information_cutoff)
            reviewers: set[str] = set()
            for basis_id in record.basis_review_ids:
                basis = self.get_review(basis_id)
                if basis is None:
                    raise ReferentialIntegrityError("unknown basis review ID")
                if (basis.target_type, basis.target_id) != (record.target_type, record.target_id):
                    raise ReferentialIntegrityError("basis reviews must reference the same exact target")
                if basis.available_to_model_at > record.information_cutoff:
                    raise PointInTimeIntegrityError("basis review was unavailable at the information cutoff")
                reviewers.add(basis.reviewer_id)
            if record.role is ReviewRole.ADJUDICATION and len(reviewers) < 2:
                raise ReferentialIntegrityError("adjudication requires at least two distinct reviewer identities")
            scope = (record.target_type.value, record.target_id, record.reviewer_id, record.role.value)
            if record.supersedes_review_id is None:
                root = self._connection.execute(
                    "SELECT 1 FROM research_reviews WHERE target_type = ? AND target_id = ? "
                    "AND reviewer_id = ? AND role = ? AND supersedes_review_id IS NULL", scope,
                ).fetchone()
                if root is not None:
                    raise ImmutableRecordConflict("review scope already has a root; supply a supersession")
            else:
                parent = self.get_review(record.supersedes_review_id)
                if parent is None:
                    raise ReferentialIntegrityError("unknown parent review ID")
                parent_scope = (parent.target_type.value, parent.target_id, parent.reviewer_id, parent.role.value)
                if parent_scope != scope:
                    raise ReferentialIntegrityError("review supersession must retain target, reviewer, and role")
                if parent.available_to_model_at > record.information_cutoff:
                    raise PointInTimeIntegrityError("parent review was unavailable at the information cutoff")
                successor = self._connection.execute(
                    "SELECT 1 FROM research_reviews WHERE supersedes_review_id = ?", (parent.review_id,)
                ).fetchone()
                if successor is not None:
                    raise ImmutableRecordConflict("review revisions must supersede the latest version")
            self._connection.execute(
                """
                INSERT INTO research_reviews (
                    review_id, target_type, target_id, decision, reviewer_id, role, rationale,
                    evidence_ids_json, information_cutoff, generated_at, available_to_model_at,
                    method_version, model_version, prompt_version, ontology_version, data_snapshot_id,
                    basis_review_ids_json, supersedes_review_id, record_hash, inserted_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.review_id, record.target_type.value, record.target_id, record.decision.value,
                    record.reviewer_id, record.role.value, record.rationale, encode_string_tuple(record.evidence_ids),
                    encode_datetime(record.information_cutoff), encode_datetime(record.generated_at),
                    encode_datetime(record.available_to_model_at), record.method_version,
                    record.model_version, record.prompt_version, record.ontology_version, record.data_snapshot_id,
                    encode_string_tuple(record.basis_review_ids), record.supersedes_review_id,
                    record_hash, self._inserted_at(),
                ),
            )
        return AppendResult(record_id=record.review_id, inserted=True)

    def append_reviews(self, records: tuple[ResearchReview, ...]) -> tuple[AppendResult, ...]:
        """Atomically append supplied reviews with parents and basis reviews first."""
        if not isinstance(records, tuple) or not records or any(
            not isinstance(record, ResearchReview) for record in records
        ):
            raise ValueError("records must be a non-empty tuple of ResearchReview values")
        if len({record.review_id for record in records}) != len(records):
            raise ValueError("records must have unique review IDs")
        with self._write_transaction():
            return tuple(self.append_review(record) for record in records)

    @staticmethod
    def _review_from_row(row: sqlite3.Row) -> ResearchReview:
        record = ResearchReview(
            review_id=row["review_id"], target_type=ReviewTargetType(row["target_type"]),
            target_id=row["target_id"], decision=ReviewDecision(row["decision"]), reviewer_id=row["reviewer_id"],
            role=ReviewRole(row["role"]), rationale=row["rationale"],
            evidence_ids=decode_string_tuple(row["evidence_ids_json"]),
            information_cutoff=decode_datetime(row["information_cutoff"]),
            generated_at=decode_datetime(row["generated_at"]),
            available_to_model_at=decode_datetime(row["available_to_model_at"]),
            method_version=row["method_version"], model_version=row["model_version"],
            prompt_version=row["prompt_version"], ontology_version=row["ontology_version"],
            data_snapshot_id=row["data_snapshot_id"],
            basis_review_ids=decode_string_tuple(row["basis_review_ids_json"]),
            supersedes_review_id=row["supersedes_review_id"],
        )
        if immutable_record_hash(record) != row["record_hash"]:
            raise ImmutableRecordConflict("stored review does not match its immutable hash")
        return record

    def get_review(self, review_id: str, *, as_of: datetime | None = None) -> ResearchReview | None:
        _require_text("review_id", review_id)
        cutoff = self._article_cutoff(as_of)
        query = "SELECT * FROM research_reviews WHERE review_id = ?"
        params: list[object] = [review_id]
        if cutoff is not None:
            query += " AND available_to_model_at <= ?"
            params.append(cutoff)
        row = self._connection.execute(query, tuple(params)).fetchone()
        return None if row is None else self._review_from_row(row)

    def list_reviews(
        self, *, target_type: ReviewTargetType | None = None, target_id: str | None = None,
        as_of: datetime | None = None, active_only: bool = False,
    ) -> tuple[ResearchReview, ...]:
        """Return review history or visible tails without deriving a winning decision."""
        if target_type is not None and not isinstance(target_type, ReviewTargetType):
            raise ValueError("target_type must be a ReviewTargetType")
        if target_id is not None:
            _require_text("target_id", target_id)
            if target_type is None:
                raise ValueError("target_id requires target_type")
        if not isinstance(active_only, bool):
            raise ValueError("active_only must be a bool")
        cutoff = self._article_cutoff(as_of)
        clauses: list[str] = []
        params: list[object] = []
        if target_type is not None:
            clauses.append("r.target_type = ?")
            params.append(target_type.value)
        if target_id is not None:
            clauses.append("r.target_id = ?")
            params.append(target_id)
        if cutoff is not None:
            clauses.append("r.available_to_model_at <= ?")
            params.append(cutoff)
        if active_only:
            child_cutoff = ""
            if cutoff is not None:
                child_cutoff = " AND child.available_to_model_at <= ?"
                params.append(cutoff)
            clauses.append(
                "NOT EXISTS (SELECT 1 FROM research_reviews child "
                "WHERE child.supersedes_review_id = r.review_id" + child_cutoff + ")"
            )
        query = "SELECT r.* FROM research_reviews r"
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY r.available_to_model_at, r.generated_at, r.review_id"
        rows = self._connection.execute(query, tuple(params)).fetchall()
        return tuple(self._review_from_row(row) for row in rows)

    def append_extraction_run(
        self, record: ExtractionRun, claims: tuple[StructuredClaim, ...]
    ) -> AppendResult:
        """Atomically seal source/rules provenance, generated claims, and abstentions.

        Claim inputs must match the run context exactly. Exact retries verify
        the actual stored claims; an unchanged run ID cannot conceal a changed
        claim payload. Raw SQL does not validate nested JSON references or spans.
        """
        if not isinstance(record, ExtractionRun):
            raise ValueError("record must be an ExtractionRun")
        if not isinstance(claims, tuple) or any(not isinstance(claim, StructuredClaim) for claim in claims):
            raise ValueError("claims must be a tuple of StructuredClaim values")
        if tuple(claim.claim_id for claim in claims) != record.claim_ids:
            raise ReferentialIntegrityError("claim inputs must match the extraction run's ordered claim IDs")
        context_fields = (
            "information_cutoff", "generated_at", "available_to_model_at", "extractor_version",
            "ontology_version", "data_snapshot_id",
        )
        for claim in claims:
            if any(getattr(claim, field) != getattr(record, field) for field in context_fields):
                raise ReferentialIntegrityError("claim context must match its extraction run")
            if (claim.model_version != "deterministic-rules-v1"
                    or claim.prompt_version != "not_applicable_no_prompt"):
                raise ReferentialIntegrityError("claim must identify the deterministic extraction model and prompt")
            if claim.evidence_ids != (record.evidence_id,):
                raise ReferentialIntegrityError("extracted claims must cite only the run's source evidence")
        record_hash = immutable_record_hash(record)
        with self._write_transaction():
            evidence = self._entity_evidence_at(
                tuple(dict.fromkeys((record.evidence_id, record.rules_evidence_id))), record.information_cutoff,
            )
            if evidence[record.rules_evidence_id].content_hash != record.rules_content_hash:
                raise ReferentialIntegrityError("rules content hash must match the persisted rules evidence")
            source_content = evidence[record.evidence_id].raw_content
            for abstention in record.abstentions:
                span = abstention.span
                if (span.evidence_id != record.evidence_id or span.end > len(source_content)
                        or source_content[span.start:span.end] != span.quote):
                    raise ReferentialIntegrityError("abstention must cite an exact span of the run's source evidence")
            existing = self.get_extraction_run(record.run_id)
            result = self._idempotent_or_conflict(
                record_id=record.run_id, record_hash=record_hash,
                existing_hash=None if existing is None else immutable_record_hash(existing),
            )
            if result is not None:
                for claim in claims:
                    stored = self.get_claim(claim.claim_id)
                    if stored is None:
                        raise ReferentialIntegrityError("stored extraction run references a missing claim")
                    if immutable_record_hash(stored) != immutable_record_hash(claim):
                        raise ImmutableRecordConflict("retry claim payload differs from its stored record")
                return result
            if claims:
                self.append_claims(claims)
            abstentions_json = json.dumps([
                {"span": {"evidence_id": item.span.evidence_id, "start": item.span.start,
                          "end": item.span.end, "quote": item.span.quote}, "reason": item.reason}
                for item in record.abstentions
            ], ensure_ascii=False, separators=(",", ":"))
            self._connection.execute(
                """
                INSERT INTO extraction_runs (
                    run_id, evidence_id, rules_evidence_id, rules_content_hash, claim_ids_json,
                    abstentions_json, information_cutoff, generated_at, available_to_model_at,
                    extractor_version, ontology_version, data_snapshot_id, record_hash, inserted_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.run_id, record.evidence_id, record.rules_evidence_id, record.rules_content_hash,
                    encode_string_tuple(record.claim_ids), abstentions_json,
                    encode_datetime(record.information_cutoff), encode_datetime(record.generated_at),
                    encode_datetime(record.available_to_model_at), record.extractor_version,
                    record.ontology_version, record.data_snapshot_id, record_hash, self._inserted_at(),
                ),
            )
        return AppendResult(record_id=record.run_id, inserted=True)

    @staticmethod
    def _extraction_run_from_row(row: sqlite3.Row) -> ExtractionRun:
        values = json.loads(row["abstentions_json"])
        span_fields = {"evidence_id", "start", "end", "quote"}
        if not isinstance(values, list) or any(
            not isinstance(value, dict) or set(value) != {"span", "reason"}
            or not isinstance(value["span"], dict) or set(value["span"]) != span_fields
            for value in values
        ):
            raise ValueError("stored abstentions must contain exact span and reason objects")
        record = ExtractionRun(
            run_id=row["run_id"], evidence_id=row["evidence_id"], rules_evidence_id=row["rules_evidence_id"],
            rules_content_hash=row["rules_content_hash"], claim_ids=decode_string_tuple(row["claim_ids_json"]),
            abstentions=tuple(ExtractionAbstention(span=EvidenceSpan(**value["span"]), reason=value["reason"])
                              for value in values),
            information_cutoff=decode_datetime(row["information_cutoff"]),
            generated_at=decode_datetime(row["generated_at"]),
            available_to_model_at=decode_datetime(row["available_to_model_at"]),
            extractor_version=row["extractor_version"], ontology_version=row["ontology_version"],
            data_snapshot_id=row["data_snapshot_id"],
        )
        if immutable_record_hash(record) != row["record_hash"]:
            raise ImmutableRecordConflict("stored extraction run does not match its immutable hash")
        return record

    def get_extraction_run(self, run_id: str, *, as_of: datetime | None = None) -> ExtractionRun | None:
        _require_text("run_id", run_id)
        cutoff = self._article_cutoff(as_of)
        query = "SELECT * FROM extraction_runs WHERE run_id = ?"
        params: list[object] = [run_id]
        if cutoff is not None:
            query += " AND available_to_model_at <= ?"
            params.append(cutoff)
        row = self._connection.execute(query, tuple(params)).fetchone()
        return None if row is None else self._extraction_run_from_row(row)

    def list_extraction_runs(self, *, as_of: datetime | None = None) -> tuple[ExtractionRun, ...]:
        cutoff = self._article_cutoff(as_of)
        query = "SELECT * FROM extraction_runs"
        params: tuple[object, ...] = ()
        if cutoff is not None:
            query += " WHERE available_to_model_at <= ?"
            params = (cutoff,)
        query += " ORDER BY available_to_model_at, generated_at, run_id"
        rows = self._connection.execute(query, params).fetchall()
        return tuple(self._extraction_run_from_row(row) for row in rows)

    def _entity_evidence_at(
        self, evidence_ids: tuple[str, ...], cutoff: datetime
    ) -> dict[str, EvidenceRecord]:
        """Revalidate canonical evidence content as well as model availability."""
        records: dict[str, EvidenceRecord] = {}
        for evidence_id in evidence_ids:
            evidence = self.get_evidence(evidence_id)
            if evidence is None:
                raise ReferentialIntegrityError(f"unknown canonical evidence ID: {evidence_id}")
            if evidence.available_to_model_at > cutoff:
                raise PointInTimeIntegrityError(
                    f"evidence {evidence_id!r} was unavailable at the information cutoff"
                )
            records[evidence_id] = evidence
        return records

    def append_entity_definition(self, record: EntityDefinition) -> AppendResult:
        """Append an explicit entity declaration or a revision of its latest version."""
        if not isinstance(record, EntityDefinition):
            raise ValueError("record must be an EntityDefinition")
        record_hash = immutable_record_hash(record)
        with self._write_transaction():
            existing = self.get_entity_version(record.entity_version_id)
            result = self._idempotent_or_conflict(
                record_id=record.entity_version_id, record_hash=record_hash,
                existing_hash=None if existing is None else immutable_record_hash(existing),
            )
            if result is not None:
                return result
            self._entity_evidence_at(record.evidence_ids, record.observed_at)
            if record.supersedes_entity_version_id is None:
                if self.get_entity(record.entity_id) is not None:
                    raise ImmutableRecordConflict("an existing entity requires a supersession")
            else:
                parent = self.get_entity_version(record.supersedes_entity_version_id)
                if parent is None:
                    raise ReferentialIntegrityError("unknown parent entity version ID")
                if (parent.entity_id, parent.entity_type) != (record.entity_id, record.entity_type):
                    raise ReferentialIntegrityError("entity supersession must retain identity and type")
                if (parent.observed_at > record.observed_at
                        or parent.available_to_model_at > record.available_to_model_at):
                    raise PointInTimeIntegrityError("entity knowledge times cannot precede its parent")
                successor = self._connection.execute(
                    "SELECT 1 FROM entity_definitions WHERE supersedes_entity_version_id = ?",
                    (parent.entity_version_id,),
                ).fetchone()
                if successor is not None:
                    raise ImmutableRecordConflict("entity revisions must supersede the latest version")
            self._connection.execute(
                """
                INSERT INTO entity_definitions (
                    entity_id, entity_version_id, entity_type, canonical_name, aliases_json,
                    ontology_version, evidence_ids_json, observed_at, available_to_model_at,
                    enabled, supersedes_entity_version_id, record_hash, inserted_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.entity_id, record.entity_version_id, record.entity_type.value,
                    record.canonical_name, encode_string_tuple(record.aliases),
                    record.ontology_version, encode_string_tuple(record.evidence_ids),
                    encode_datetime(record.observed_at), encode_datetime(record.available_to_model_at),
                    int(record.enabled), record.supersedes_entity_version_id,
                    record_hash, self._inserted_at(),
                ),
            )
        return AppendResult(record_id=record.entity_version_id, inserted=True)

    @staticmethod
    def _entity_definition_from_row(row: sqlite3.Row) -> EntityDefinition:
        record = EntityDefinition(
            entity_id=row["entity_id"], entity_version_id=row["entity_version_id"],
            entity_type=EntityType(row["entity_type"]), canonical_name=row["canonical_name"],
            aliases=decode_string_tuple(row["aliases_json"]), ontology_version=row["ontology_version"],
            evidence_ids=decode_string_tuple(row["evidence_ids_json"]),
            observed_at=decode_datetime(row["observed_at"]),
            available_to_model_at=decode_datetime(row["available_to_model_at"]),
            enabled=bool(row["enabled"]),
            supersedes_entity_version_id=row["supersedes_entity_version_id"],
        )
        if immutable_record_hash(record) != row["record_hash"]:
            raise ImmutableRecordConflict("stored entity does not match its immutable hash")
        return record

    def get_entity_version(
        self, entity_version_id: str, *, as_of: datetime | None = None
    ) -> EntityDefinition | None:
        _require_text("entity_version_id", entity_version_id)
        cutoff = self._article_cutoff(as_of)
        query = "SELECT * FROM entity_definitions WHERE entity_version_id = ?"
        params: list[object] = [entity_version_id]
        if cutoff is not None:
            query += " AND available_to_model_at <= ?"
            params.append(cutoff)
        row = self._connection.execute(query, tuple(params)).fetchone()
        return None if row is None else self._entity_definition_from_row(row)

    def get_entity(
        self, entity_id: str, *, as_of: datetime | None = None
    ) -> EntityDefinition | None:
        """Return the latest visible declaration, including a disabled version."""
        _require_text("entity_id", entity_id)
        records = self._latest_entity_definitions(entity_id=entity_id, as_of=as_of)
        return None if not records else records[0]

    def _latest_entity_definitions(
        self, *, entity_id: str | None, as_of: datetime | None
    ) -> tuple[EntityDefinition, ...]:
        cutoff = self._article_cutoff(as_of)
        clauses: list[str] = []
        params: list[object] = []
        if entity_id is not None:
            clauses.append("e.entity_id = ?")
            params.append(entity_id)
        if cutoff is not None:
            clauses.append("e.available_to_model_at <= ?")
            params.append(cutoff)
        child_cutoff = ""
        if cutoff is not None:
            child_cutoff = " AND child.available_to_model_at <= ?"
            params.append(cutoff)
        clauses.append(
            "NOT EXISTS (SELECT 1 FROM entity_definitions child "
            "WHERE child.supersedes_entity_version_id = e.entity_version_id"
            + child_cutoff + ")"
        )
        query = "SELECT e.* FROM entity_definitions e WHERE " + " AND ".join(clauses)
        query += " ORDER BY e.entity_id"
        rows = self._connection.execute(query, tuple(params)).fetchall()
        return tuple(self._entity_definition_from_row(row) for row in rows)

    def list_entities(self, *, as_of: datetime | None = None) -> tuple[EntityDefinition, ...]:
        """Return one latest visible version per identity without filtering disabled rows."""
        return self._latest_entity_definitions(entity_id=None, as_of=as_of)

    def list_entity_versions(
        self, entity_id: str | None = None, *, as_of: datetime | None = None
    ) -> tuple[EntityDefinition, ...]:
        """Return each identity's history in root-to-tail order, including timestamp ties."""
        if entity_id is not None:
            _require_text("entity_id", entity_id)
        cutoff = self._article_cutoff(as_of)
        clauses: list[str] = []
        params: list[object] = []
        if entity_id is not None:
            clauses.append("entity_id = ?")
            params.append(entity_id)
        if cutoff is not None:
            clauses.append("available_to_model_at <= ?")
            params.append(cutoff)
        query = "SELECT * FROM entity_definitions"
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        rows = self._connection.execute(query, tuple(params)).fetchall()
        records = tuple(self._entity_definition_from_row(row) for row in rows)
        children = {record.supersedes_entity_version_id: record for record in records
                    if record.supersedes_entity_version_id is not None}
        roots = sorted((record for record in records if record.supersedes_entity_version_id is None),
                       key=lambda record: record.entity_id)
        result: list[EntityDefinition] = []
        for root in roots:
            current: EntityDefinition | None = root
            while current is not None:
                result.append(current)
                current = children.get(current.entity_version_id)
        if len(result) != len(records):
            raise ReferentialIntegrityError("stored entity versions do not form complete linear histories")
        return tuple(result)

    def append_claim_mention(self, record: ClaimMention) -> AppendResult:
        """Persist an explicit resolution state with exact, claim-contained citations.

        A supplied identity is not authenticated by this check. Pinned earlier
        entity versions remain eligible when enabled in that exact declaration.
        JSON-array references and exact spans are validated here, not by raw SQL.
        """
        if not isinstance(record, ClaimMention):
            raise ValueError("record must be a ClaimMention")
        record_hash = immutable_record_hash(record)
        with self._write_transaction():
            existing = self.get_claim_mention(record.mention_id)
            result = self._idempotent_or_conflict(
                record_id=record.mention_id, record_hash=record_hash,
                existing_hash=None if existing is None else immutable_record_hash(existing),
            )
            if result is not None:
                return result
            claim = self.get_claim(record.claim_id)
            if claim is None:
                raise ReferentialIntegrityError("unknown claim ID")
            if claim.available_to_model_at > record.information_cutoff:
                raise PointInTimeIntegrityError("claim was unavailable at the information cutoff")
            span = record.span
            if not any(
                cited.evidence_id == span.evidence_id
                and cited.start <= span.start and span.end <= cited.end
                for cited in claim.spans
            ):
                raise ReferentialIntegrityError("mention span must be contained in a cited claim span")
            evidence_ids = tuple(dict.fromkeys((span.evidence_id, *record.basis_evidence_ids)))
            evidence = self._entity_evidence_at(evidence_ids, record.information_cutoff)
            content = evidence[span.evidence_id].raw_content
            if span.end > len(content) or content[span.start:span.end] != span.quote:
                raise ReferentialIntegrityError("mention span does not match exact stored evidence")
            identities: set[str] = set()
            for version_id in record.entity_version_ids:
                entity = self.get_entity_version(version_id)
                if entity is None:
                    raise ReferentialIntegrityError(f"unknown entity version ID: {version_id}")
                if entity.available_to_model_at > record.information_cutoff:
                    raise PointInTimeIntegrityError("entity version was unavailable at the information cutoff")
                if not entity.enabled:
                    raise ReferentialIntegrityError("mention cannot reference a disabled entity version")
                if entity.ontology_version != record.ontology_version:
                    raise ReferentialIntegrityError("entity and mention ontology versions must match")
                if entity.entity_id in identities:
                    raise ReferentialIntegrityError("mention candidates must identify distinct entities")
                identities.add(entity.entity_id)
            if record.supersedes_mention_id is None:
                root = self._connection.execute(
                    "SELECT 1 FROM claim_mentions WHERE claim_id = ? AND evidence_id = ? "
                    "AND span_start = ? AND span_end = ? AND supersedes_mention_id IS NULL",
                    (record.claim_id, span.evidence_id, span.start, span.end),
                ).fetchone()
                if root is not None:
                    raise ImmutableRecordConflict("mention scope already has a root; supply a supersession")
            else:
                parent = self.get_claim_mention(record.supersedes_mention_id)
                if parent is None:
                    raise ReferentialIntegrityError("unknown parent mention ID")
                if parent.claim_id != record.claim_id or parent.span != span:
                    raise ReferentialIntegrityError("mention supersession must retain claim and exact span")
                if parent.available_to_model_at > record.information_cutoff:
                    raise PointInTimeIntegrityError("parent mention was unavailable at the information cutoff")
                successor = self._connection.execute(
                    "SELECT 1 FROM claim_mentions WHERE supersedes_mention_id = ?",
                    (parent.mention_id,),
                ).fetchone()
                if successor is not None:
                    raise ImmutableRecordConflict("mention revisions must supersede the latest version")
            self._connection.execute(
                """
                INSERT INTO claim_mentions (
                    mention_id, claim_id, evidence_id, span_start, span_end, quote,
                    status, entity_version_ids_json, basis_evidence_ids_json,
                    information_cutoff, generated_at, available_to_model_at,
                    method, method_version, ontology_version, data_snapshot_id,
                    supersedes_mention_id, record_hash, inserted_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.mention_id, record.claim_id, span.evidence_id, span.start, span.end,
                    span.quote, record.status.value, encode_string_tuple(record.entity_version_ids),
                    encode_string_tuple(record.basis_evidence_ids),
                    encode_datetime(record.information_cutoff), encode_datetime(record.generated_at),
                    encode_datetime(record.available_to_model_at), record.method, record.method_version,
                    record.ontology_version, record.data_snapshot_id, record.supersedes_mention_id,
                    record_hash, self._inserted_at(),
                ),
            )
        return AppendResult(record_id=record.mention_id, inserted=True)

    def append_claim_mentions(self, records: tuple[ClaimMention, ...]) -> tuple[AppendResult, ...]:
        """Atomically append a non-empty supplied batch in parent-before-child order."""
        if not isinstance(records, tuple) or not records or any(
            not isinstance(record, ClaimMention) for record in records
        ):
            raise ValueError("records must be a non-empty tuple of ClaimMention values")
        if len({record.mention_id for record in records}) != len(records):
            raise ValueError("records must have unique mention IDs")
        with self._write_transaction():
            return tuple(self.append_claim_mention(record) for record in records)

    @staticmethod
    def _claim_mention_from_row(row: sqlite3.Row) -> ClaimMention:
        record = ClaimMention(
            mention_id=row["mention_id"], claim_id=row["claim_id"],
            span=EvidenceSpan(evidence_id=row["evidence_id"], start=row["span_start"],
                              end=row["span_end"], quote=row["quote"]),
            status=MentionStatus(row["status"]),
            entity_version_ids=decode_string_tuple(row["entity_version_ids_json"]),
            basis_evidence_ids=decode_string_tuple(row["basis_evidence_ids_json"]),
            information_cutoff=decode_datetime(row["information_cutoff"]),
            generated_at=decode_datetime(row["generated_at"]),
            available_to_model_at=decode_datetime(row["available_to_model_at"]),
            method=row["method"], method_version=row["method_version"],
            ontology_version=row["ontology_version"], data_snapshot_id=row["data_snapshot_id"],
            supersedes_mention_id=row["supersedes_mention_id"],
        )
        if immutable_record_hash(record) != row["record_hash"]:
            raise ImmutableRecordConflict("stored mention does not match its immutable hash")
        return record

    def get_claim_mention(
        self, mention_id: str, *, as_of: datetime | None = None
    ) -> ClaimMention | None:
        """Read one immutable mention observation, including superseded observations."""
        _require_text("mention_id", mention_id)
        cutoff = self._article_cutoff(as_of)
        query = "SELECT * FROM claim_mentions WHERE mention_id = ?"
        params: list[object] = [mention_id]
        if cutoff is not None:
            query += " AND available_to_model_at <= ?"
            params.append(cutoff)
        row = self._connection.execute(query, tuple(params)).fetchone()
        return None if row is None else self._claim_mention_from_row(row)

    def list_claim_mentions(
        self, *, claim_id: str | None = None, as_of: datetime | None = None,
        active_only: bool = False,
    ) -> tuple[ClaimMention, ...]:
        """Return history or one visible tail per mention scope in one read snapshot."""
        if claim_id is not None:
            _require_text("claim_id", claim_id)
        if not isinstance(active_only, bool):
            raise ValueError("active_only must be a bool")
        cutoff = self._article_cutoff(as_of)
        clauses: list[str] = []
        params: list[object] = []
        if claim_id is not None:
            clauses.append("m.claim_id = ?")
            params.append(claim_id)
        if cutoff is not None:
            clauses.append("m.available_to_model_at <= ?")
            params.append(cutoff)
        if active_only:
            child_cutoff = ""
            if cutoff is not None:
                child_cutoff = " AND child.available_to_model_at <= ?"
                params.append(cutoff)
            clauses.append(
                "NOT EXISTS (SELECT 1 FROM claim_mentions child "
                "WHERE child.supersedes_mention_id = m.mention_id" + child_cutoff + ")"
            )
        query = "SELECT m.* FROM claim_mentions m"
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY m.available_to_model_at, m.generated_at, m.mention_id"
        rows = self._connection.execute(query, tuple(params)).fetchall()
        return tuple(self._claim_mention_from_row(row) for row in rows)

    def append_claim(self, record: StructuredClaim) -> AppendResult:
        """Persist a supplied claim after verifying every cited evidence span.

        Offsets are Python Unicode code-point positions in the exact stored
        text, including embedded NULs. These checks establish citation location
        and point-in-time availability, not semantic entailment or claim truth.
        Raw SQL writes do not receive this span validation.
        """
        if not isinstance(record, StructuredClaim):
            raise ValueError("record must be a StructuredClaim")
        record_hash = immutable_record_hash(record)
        with self._write_transaction():
            existing = self.get_claim(record.claim_id)
            result = self._idempotent_or_conflict(
                record_id=record.claim_id,
                record_hash=record_hash,
                existing_hash=(
                    None if existing is None else immutable_record_hash(existing)
                ),
            )
            if result is not None:
                return result

            evidence_by_id: dict[str, EvidenceRecord] = {}
            for evidence_id in record.evidence_ids:
                evidence = self.get_evidence(evidence_id)
                if evidence is None:
                    raise ReferentialIntegrityError(
                        f"unknown canonical evidence ID: {evidence_id}"
                    )
                if evidence.available_to_model_at > record.information_cutoff:
                    raise PointInTimeIntegrityError(
                        f"evidence {evidence_id!r} was unavailable at the information cutoff"
                    )
                evidence_by_id[evidence_id] = evidence
            for span in record.spans:
                content = evidence_by_id[span.evidence_id].raw_content
                if span.end > len(content) or content[span.start:span.end] != span.quote:
                    raise ReferentialIntegrityError(
                        f"evidence span does not match stored content for {span.evidence_id!r}"
                    )

            if record.parent_claim_id is None:
                family_root = self._connection.execute(
                    "SELECT claim_id FROM structured_claims WHERE claim_family_id = ? "
                    "AND parent_claim_id IS NULL",
                    (record.claim_family_id,),
                ).fetchone()
                if family_root is not None:
                    raise ImmutableRecordConflict(
                        "claim family already has a root; revisions require an explicit parent"
                    )
            else:
                parent = self.get_claim(record.parent_claim_id)
                if parent is None:
                    raise ReferentialIntegrityError("unknown parent claim ID")
                if parent.claim_family_id != record.claim_family_id:
                    raise ReferentialIntegrityError("parent claim belongs to another family")
                if parent.available_to_model_at > record.information_cutoff:
                    raise PointInTimeIntegrityError(
                        "parent claim was unavailable at the information cutoff"
                    )

            spans_json = json.dumps(
                [
                    {"evidence_id": span.evidence_id, "start": span.start,
                     "end": span.end, "quote": span.quote}
                    for span in record.spans
                ],
                ensure_ascii=False,
                separators=(",", ":"),
            )
            self._connection.execute(
                """
                INSERT INTO structured_claims (
                    claim_id, claim_family_id, claim_type, statement, status,
                    spans_json, information_cutoff, generated_at, available_to_model_at,
                    extractor_version, model_version, prompt_version, ontology_version,
                    data_snapshot_id, parent_claim_id, lineage_relation, record_hash,
                    inserted_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.claim_id, record.claim_family_id, record.claim_type,
                    record.statement, record.status.value, spans_json,
                    encode_datetime(record.information_cutoff),
                    encode_datetime(record.generated_at),
                    encode_datetime(record.available_to_model_at),
                    record.extractor_version, record.model_version,
                    record.prompt_version, record.ontology_version,
                    record.data_snapshot_id, record.parent_claim_id,
                    None if record.lineage_relation is None else record.lineage_relation.value,
                    record_hash, self._inserted_at(),
                ),
            )
        return AppendResult(record_id=record.claim_id, inserted=True)

    def append_claims(
        self, records: tuple[StructuredClaim, ...]
    ) -> tuple[AppendResult, ...]:
        """Append a supplied ordered batch atomically; parents must precede children."""
        if not isinstance(records, tuple) or not records or any(
            not isinstance(record, StructuredClaim) for record in records
        ):
            raise ValueError("records must be a non-empty tuple of StructuredClaim values")
        if len({record.claim_id for record in records}) != len(records):
            raise ValueError("records must have unique claim IDs")
        with self._write_transaction():
            return tuple(self.append_claim(record) for record in records)

    @staticmethod
    def _claim_from_row(row: sqlite3.Row) -> StructuredClaim:
        span_values = json.loads(row["spans_json"])
        span_fields = {"evidence_id", "start", "end", "quote"}
        if not isinstance(span_values, list) or any(
            not isinstance(value, dict) or set(value) != span_fields
            for value in span_values
        ):
            raise ValueError("stored spans_json must contain exact EvidenceSpan objects")
        record = StructuredClaim(
            claim_id=row["claim_id"], claim_family_id=row["claim_family_id"],
            claim_type=row["claim_type"], statement=row["statement"],
            status=EvidenceStatus(row["status"]),
            spans=tuple(EvidenceSpan(**value) for value in span_values),
            information_cutoff=decode_datetime(row["information_cutoff"]),
            generated_at=decode_datetime(row["generated_at"]),
            available_to_model_at=decode_datetime(row["available_to_model_at"]),
            extractor_version=row["extractor_version"], model_version=row["model_version"],
            prompt_version=row["prompt_version"], ontology_version=row["ontology_version"],
            data_snapshot_id=row["data_snapshot_id"], parent_claim_id=row["parent_claim_id"],
            lineage_relation=(None if row["lineage_relation"] is None
                              else LineageRelation(row["lineage_relation"])),
        )
        if immutable_record_hash(record) != row["record_hash"]:
            raise ImmutableRecordConflict("stored claim does not match its immutable hash")
        return record

    def get_claim(
        self, claim_id: str, *, as_of: datetime | None = None
    ) -> StructuredClaim | None:
        """Return one model-visible audit record, including later revised records."""
        _require_text("claim_id", claim_id)
        cutoff = self._article_cutoff(as_of)
        query = "SELECT * FROM structured_claims WHERE claim_id = ?"
        params: list[object] = [claim_id]
        if cutoff is not None:
            query += " AND available_to_model_at <= ?"
            params.append(cutoff)
        row = self._connection.execute(query, tuple(params)).fetchone()
        return None if row is None else self._claim_from_row(row)

    def list_claims(
        self, *, claim_family_id: str | None = None, as_of: datetime | None = None
    ) -> tuple[StructuredClaim, ...]:
        """Return visible history; later corrections never hide earlier assertions."""
        if claim_family_id is not None:
            _require_text("claim_family_id", claim_family_id)
        cutoff = self._article_cutoff(as_of)
        clauses: list[str] = []
        params: list[object] = []
        if claim_family_id is not None:
            clauses.append("claim_family_id = ?")
            params.append(claim_family_id)
        if cutoff is not None:
            clauses.append("available_to_model_at <= ?")
            params.append(cutoff)
        query = "SELECT * FROM structured_claims"
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY available_to_model_at, generated_at, claim_id"
        rows = self._connection.execute(query, tuple(params)).fetchall()
        return tuple(self._claim_from_row(row) for row in rows)

    def append_event(self, event: Event) -> AppendResult:
        record_hash = immutable_record_hash(event)
        with self._write_transaction():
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
        with self._write_transaction():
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

        with self._write_transaction():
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
        with self._write_transaction():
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
            self._visible_evidence_rows(forecast.evidence_ids, forecast.information_cutoff)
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

    @staticmethod
    def _require_snapshot_input(
        record: StructuredClaim | ClaimMention | EntityDefinition | ResearchReview | EventAssembly | None,
        label: str, cutoff: datetime,
    ) -> None:
        if record is None:
            raise ReferentialIntegrityError(f"unknown {label}")
        if record.available_to_model_at > cutoff:
            raise PointInTimeIntegrityError(f"{label} was unavailable at the information cutoff")

    def _pinned_entities(
        self, version_ids: tuple[str, ...], cutoff: datetime, ontology_version: str
    ) -> tuple[EntityDefinition, ...]:
        entities: list[EntityDefinition] = []
        for version_id in version_ids:
            entity = self.get_entity_version(version_id)
            self._require_snapshot_input(entity, "entity version", cutoff)
            if not entity.enabled or entity.ontology_version != ontology_version:
                raise ReferentialIntegrityError("pinned entities must be enabled with matching ontology")
            entities.append(entity)
        if len({entity.entity_id for entity in entities}) != len(entities):
            raise ReferentialIntegrityError("pin exactly one version per entity identity")
        return tuple(entities)

    def _pinned_review_evidence(
        self, review_ids: tuple[str, ...], targets: set[tuple[ReviewTargetType, str]],
        cutoff: datetime, ontology_version: str,
    ) -> set[str]:
        # Pin supplied decisions and their adjudication basis; do not infer a vote,
        # promote a claim's status, or certify an edge's causal validity.
        evidence: set[str] = set()
        pending = list(review_ids)
        visited: set[str] = set()
        while pending:
            review_id = pending.pop()
            if review_id in visited:
                continue
            visited.add(review_id)
            review = self.get_review(review_id)
            self._require_snapshot_input(review, "review", cutoff)
            if (review.target_type, review.target_id) not in targets:
                raise ReferentialIntegrityError("review must target an exact pinned input")
            if review.ontology_version != ontology_version:
                raise ReferentialIntegrityError("review and snapshot ontology versions must match")
            evidence.update(review.evidence_ids)
            pending.extend(review.basis_review_ids)
        return evidence

    def _insert_snapshot(self, record: EventAssembly | TemporalGraphSnapshot) -> None:
        table = "event_assemblies" if isinstance(record, EventAssembly) else "temporal_graph_snapshots"
        values = json.loads(canonical_record_json(record))
        values = {(key + "_json" if isinstance(value, list) else key):
                  (encode_string_tuple(tuple(value)) if isinstance(value, list) else value)
                  for key, value in values.items()}
        values.update(record_hash=immutable_record_hash(record), inserted_at=self._inserted_at())
        self._connection.execute(
            f"INSERT INTO {table} ({', '.join(values)}) VALUES ({', '.join('?' for _ in values)})",
            tuple(values.values()),
        )

    @staticmethod
    def _snapshot_from_row(
        row: sqlite3.Row, *, graph: bool,
    ) -> EventAssembly | TemporalGraphSnapshot:
        values = dict(row)
        expected_hash = values.pop("record_hash")
        values.pop("inserted_at")
        values = {(key[:-5] if key.endswith("_json") else key):
                  (decode_string_tuple(value) if key.endswith("_json") else value)
                  for key, value in values.items()}
        for name in ("information_cutoff", "generated_at", "available_to_model_at"):
            values[name] = decode_datetime(values[name])
        if graph:
            values["horizon"] = Horizon(values["horizon"])
            record = TemporalGraphSnapshot(**values)
        else:
            record = EventAssembly(**values)
        if immutable_record_hash(record) != expected_hash:
            raise ImmutableRecordConflict("stored analytical snapshot does not match its immutable hash")
        return record

    def append_event_assembly(self, event: Event, record: EventAssembly) -> AppendResult:
        """Atomically append a supplied event and its exact, model-visible input pins.

        Claims must agree on declared type/status. Summary and scores remain
        supplied judgments. No semantic entailment, identity or truth is inferred.
        """
        if not isinstance(event, Event) or not isinstance(record, EventAssembly):
            raise ValueError("event and record must be Event and EventAssembly values")
        if (event.event_id != record.event_id
                or event.available_to_model_at != record.available_to_model_at):
            raise ReferentialIntegrityError("event and assembly must share ID and model availability")
        with self._write_transaction():
            existing = self.get_event_assembly(record.assembly_id)
            result = self._idempotent_or_conflict(
                record_id=record.assembly_id, record_hash=immutable_record_hash(record),
                existing_hash=None if existing is None else immutable_record_hash(existing),
            )
            if result is not None:
                # Retry includes the immutable event payload, not only its pins.
                self.append_event(event)
                return result
            if self.get_event(event.event_id) is not None:
                raise ImmutableRecordConflict("an existing event cannot acquire new assembly provenance")
            cutoff = record.information_cutoff
            if event.parent_event_id is not None:
                self._visible_event_row(event.parent_event_id, cutoff)
            evidence_ids: set[str] = set()
            claim_evidence_ids: set[str] = set()
            for claim_id in record.claim_ids:
                claim = self.get_claim(claim_id)
                self._require_snapshot_input(claim, "claim", cutoff)
                if (claim.claim_type != event.event_type or claim.status != event.evidence_status
                        or claim.ontology_version != record.ontology_version):
                    raise ReferentialIntegrityError("claims must match event type/status and assembly ontology")
                claim_evidence_ids.update(span.evidence_id for span in claim.spans)
            evidence_ids.update(claim_evidence_ids)
            mentioned_claims: set[str] = set()
            mentioned_versions: set[str] = set()
            for mention_id in record.mention_ids:
                mention = self.get_claim_mention(mention_id)
                self._require_snapshot_input(mention, "mention", cutoff)
                if (mention.claim_id not in record.claim_ids or mention.status is not MentionStatus.RESOLVED
                        or mention.ontology_version != record.ontology_version):
                    raise ReferentialIntegrityError("assembly mentions must resolve pinned claims in its ontology")
                mentioned_claims.add(mention.claim_id)
                mentioned_versions.update(mention.entity_version_ids)
                evidence_ids.update(mention.basis_evidence_ids)
                evidence_ids.add(mention.span.evidence_id)
            if mentioned_claims != set(record.claim_ids) or mentioned_versions != set(record.entity_version_ids):
                raise ReferentialIntegrityError("each claim needs a resolved mention and exact entity-version pins")
            entities = self._pinned_entities(record.entity_version_ids, cutoff, record.ontology_version)
            if set(event.entities) != {entity.entity_id for entity in entities}:
                raise ReferentialIntegrityError("event entities must be the pinned stable entity IDs")
            for entity in entities:
                evidence_ids.update(entity.evidence_ids)
            targets = {(ReviewTargetType.CLAIM, value) for value in record.claim_ids}
            targets.update((ReviewTargetType.MENTION, value) for value in record.mention_ids)
            evidence_ids.update(self._pinned_review_evidence(
                record.review_ids, targets, cutoff, record.ontology_version
            ))
            if set(record.evidence_ids) != evidence_ids or set(event.evidence_ids) != evidence_ids:
                raise ReferentialIntegrityError("event and assembly evidence must equal the pinned input evidence closure")
            evidence = self._entity_evidence_at(record.evidence_ids, cutoff)
            sources = [evidence[value] for value in sorted(claim_evidence_ids)]
            updates = [source.last_updated_at for source in sources if source.last_updated_at is not None]
            if (event.first_published_at != min(source.first_published_at for source in sources)
                    or event.retrieved_at != max(source.retrieved_at for source in sources)
                    or event.last_updated_at != (max(updates) if updates else None)):
                raise ReferentialIntegrityError("event source times must summarize the cited claim source versions")
            if not any((event.source_name, event.source_tier) == (source.source_name, source.source_tier)
                       for source in sources):
                raise ReferentialIntegrityError("event attribution must name a cited claim source")
            self.append_event(event)
            self._insert_snapshot(record)
        return AppendResult(record_id=record.assembly_id, inserted=True)

    def get_event_assembly(
        self, assembly_id: str, *, as_of: datetime | None = None
    ) -> EventAssembly | None:
        _require_text("assembly_id", assembly_id)
        cutoff = self._article_cutoff(as_of)
        query = "SELECT * FROM event_assemblies WHERE assembly_id = ?"
        params: list[object] = [assembly_id]
        if cutoff is not None:
            query += " AND available_to_model_at <= ?"
            params.append(cutoff)
        row = self._connection.execute(query, tuple(params)).fetchone()
        return None if row is None else self._snapshot_from_row(row, graph=False)

    def list_event_assemblies(self, *, as_of: datetime | None = None) -> tuple[EventAssembly, ...]:
        cutoff = self._article_cutoff(as_of)
        query = "SELECT * FROM event_assemblies"
        if cutoff is not None:
            query += " WHERE available_to_model_at <= ?"
        query += " ORDER BY available_to_model_at, assembly_id"
        rows = self._connection.execute(query, () if cutoff is None else (cutoff,)).fetchall()
        return tuple(self._snapshot_from_row(row, graph=False) for row in rows)

    def append_temporal_graph_snapshot(self, record: TemporalGraphSnapshot) -> AppendResult:
        """Persist a structurally checked hypothesis graph, never causal validation."""
        if not isinstance(record, TemporalGraphSnapshot):
            raise ValueError("record must be a TemporalGraphSnapshot")
        with self._write_transaction():
            existing = self.get_temporal_graph_snapshot(record.snapshot_id)
            result = self._idempotent_or_conflict(
                record_id=record.snapshot_id, record_hash=immutable_record_hash(record),
                existing_hash=None if existing is None else immutable_record_hash(existing),
            )
            if result is not None:
                return result
            cutoff = record.information_cutoff
            assembly = self.get_event_assembly(record.assembly_id)
            self._require_snapshot_input(assembly, "assembly", cutoff)
            if assembly.ontology_version != record.ontology_version:
                raise ReferentialIntegrityError("graph and assembly ontology versions must match")
            entities = self._pinned_entities(record.entity_version_ids, cutoff, record.ontology_version)
            # An assembled identity cannot silently change version downstream.
            if not set(assembly.entity_version_ids).issubset(record.entity_version_ids):
                raise ReferentialIntegrityError("graph must retain all assembly entity-version pins")
            evidence_ids = set(assembly.evidence_ids)
            for entity in entities:
                evidence_ids.update(entity.evidence_ids)
            edges: list[CausalEdge] = []
            for edge_id in record.edge_ids:
                row = self._connection.execute("SELECT * FROM causal_edges WHERE edge_id = ?", (edge_id,)).fetchone()
                if row is None:
                    raise ReferentialIntegrityError("unknown graph edge")
                edge = self._edge_from_row(row)
                if immutable_record_hash(edge) != row["record_hash"]:
                    raise ImmutableRecordConflict("stored causal edge does not match its immutable hash")
                if edge.generated_at > cutoff:
                    raise PointInTimeIntegrityError("edge was unavailable at the information cutoff")
                if edge.event_id != assembly.event_id:
                    raise ReferentialIntegrityError("graph edges must reference the assembled event")
                edges.append(edge)
                evidence_ids.update(edge.evidence_ids)
            targets = {(ReviewTargetType.CAUSAL_EDGE, value) for value in record.edge_ids}
            evidence_ids.update(self._pinned_review_evidence(
                record.review_ids, targets, cutoff, record.ontology_version
            ))
            if set(record.evidence_ids) != evidence_ids:
                raise ReferentialIntegrityError("graph evidence must equal the pinned input evidence closure")
            self._entity_evidence_at(record.evidence_ids, cutoff)
            validate_temporal_graph(tuple(edges), entities)
            self._insert_snapshot(record)
        return AppendResult(record_id=record.snapshot_id, inserted=True)

    def get_temporal_graph_snapshot(
        self, snapshot_id: str, *, as_of: datetime | None = None
    ) -> TemporalGraphSnapshot | None:
        _require_text("snapshot_id", snapshot_id)
        cutoff = self._article_cutoff(as_of)
        query = "SELECT * FROM temporal_graph_snapshots WHERE snapshot_id = ?"
        params: list[object] = [snapshot_id]
        if cutoff is not None:
            query += " AND available_to_model_at <= ?"
            params.append(cutoff)
        row = self._connection.execute(query, tuple(params)).fetchone()
        return None if row is None else self._snapshot_from_row(row, graph=True)

    def list_temporal_graph_snapshots(
        self, *, as_of: datetime | None = None
    ) -> tuple[TemporalGraphSnapshot, ...]:
        cutoff = self._article_cutoff(as_of)
        query = "SELECT * FROM temporal_graph_snapshots"
        if cutoff is not None:
            query += " WHERE available_to_model_at <= ?"
        query += " ORDER BY available_to_model_at, snapshot_id"
        rows = self._connection.execute(query, () if cutoff is None else (cutoff,)).fetchall()
        return tuple(self._snapshot_from_row(row, graph=True) for row in rows)
