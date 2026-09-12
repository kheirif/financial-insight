"""Offline normalization of supplied regulator/government documents and revisions."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timezone
from enum import Enum
import json
import re
from typing import Literal, TypeVar
from urllib.parse import quote, urlsplit

from .contracts import (
    EvidenceStatus,
    IngestionEnvelope,
    LineageRelation,
    SourceType,
    SourceUse,
)


_REQUIRED = frozenset({
    "source_id", "source_version_id", "authority_id", "jurisdiction",
    "document_id", "document_type", "canonical_url", "title", "evidence_status",
    "first_published_at", "retrieved_at", "available_to_model_at", "requested_uses",
})
_OPTIONAL = frozenset({
    "last_updated_at", "language", "metadata_json", "document_version",
    "root_document_id", "parent_evidence_id", "lineage_relation", "effective_date",
})
_EnumValue = TypeVar("_EnumValue", bound=Enum)


def _text(name: str, value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be non-empty text")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError(f"{name} must be UTF-8-encodable text") from exc
    return value


def _canonical_url(value: object) -> str:
    text = _text("canonical_url", value)
    if re.search(r"[\s\x00-\x1f\x7f-\x9f]", text):
        raise ValueError("canonical_url cannot contain whitespace or control characters")
    try:
        parsed = urlsplit(text)
        # Accessing .port validates malformed and out-of-range ports locally.
        parsed.port
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
        ):
            raise ValueError("canonical_url must be an absolute HTTP(S) URL without credentials")
    except ValueError as exc:
        raise ValueError("canonical_url must be an absolute HTTP(S) URL without credentials") from exc
    return text


def _timestamp(name: str, value: object) -> datetime:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError as exc:
            raise ValueError(f"{name} must be an aware ISO 8601 datetime") from exc
    if (
        not isinstance(value, datetime)
        or value.tzinfo is None
        or value.utcoffset() is None
    ):
        raise ValueError(f"{name} must be a timezone-aware datetime or ISO 8601 string")
    return value.astimezone(timezone.utc)


def _effective_date(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value) is None:
        raise ValueError("effective_date must be a YYYY-MM-DD calendar date string or None")
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("effective_date must be a valid YYYY-MM-DD calendar date") from exc
    return value


def _enum(enum_type: type[_EnumValue], name: str, value: object) -> _EnumValue:
    if isinstance(value, enum_type):
        return value
    if isinstance(value, str):
        try:
            return enum_type(value)
        except ValueError:
            pass
    raise ValueError(f"{name} must be a {enum_type.__name__} member or value string")


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"metadata_json cannot contain non-JSON constant {value}")


@dataclass(frozen=True, slots=True)
class RegulatorGovernmentAdapter:
    """Normalize explicit document metadata without retrieval or content parsing.

    The required source category is a caller declaration, not source
    authentication. Effective dates remain civil-date metadata and never supply
    or replace evidence timestamps. See docs/regulator_government_adapter.md.
    """

    source_type: Literal[SourceType.REGULATOR, SourceType.GOVERNMENT]

    def __post_init__(self) -> None:
        if not isinstance(self.source_type, SourceType) or self.source_type not in {
            SourceType.REGULATOR, SourceType.GOVERNMENT,
        }:
            raise ValueError("source_type must be SourceType.REGULATOR or SourceType.GOVERNMENT")

    @property
    def adapter_name(self) -> str:
        return "regulator-government"

    @property
    def adapter_version(self) -> str:
        return "1"

    def to_envelope(
        self, raw_content: str, *, metadata: Mapping[str, object]
    ) -> IngestionEnvelope:
        if not isinstance(metadata, Mapping):
            raise ValueError("metadata must be a mapping")
        values = dict(metadata)
        if any(not isinstance(key, str) for key in values):
            raise ValueError("metadata keys must be strings")
        missing = _REQUIRED - values.keys()
        unknown = values.keys() - (_REQUIRED | _OPTIONAL)
        if missing or unknown:
            raise ValueError(
                f"invalid regulator/government metadata keys: missing={sorted(missing)}, "
                f"unknown={sorted(unknown)}"
            )

        source_id = _text("source_id", values["source_id"])
        source_version_id = _text("source_version_id", values["source_version_id"])
        authority_id = _text("authority_id", values["authority_id"])
        jurisdiction = _text("jurisdiction", values["jurisdiction"])
        document_id = _text("document_id", values["document_id"])
        document_type = _text("document_type", values["document_type"])
        canonical_url = _canonical_url(values["canonical_url"])
        effective_date = _effective_date(values.get("effective_date"))
        version = values.get("document_version", 1)
        if not isinstance(version, int) or isinstance(version, bool) or version < 1:
            raise ValueError("document_version must be a positive integer")
        root_document_id = _text(
            "root_document_id", values.get("root_document_id", document_id)
        )
        parent = values.get("parent_evidence_id")
        parent_id = None if parent is None else _text("parent_evidence_id", parent)
        relation_value = values.get("lineage_relation")
        relation = (
            None if relation_value is None
            else _enum(LineageRelation, "lineage_relation", relation_value)
        )
        if root_document_id != document_id and (parent_id is None or relation is None):
            raise ValueError(
                "a different root document requires explicit parent and lineage relation"
            )
        if root_document_id == document_id and version == 1 and parent_id is not None:
            raise ValueError("an initial root document cannot have a parent")
        if version > 1 and (parent_id is None or relation is None):
            raise ValueError(
                "document_version above 1 requires explicit parent and lineage relation"
            )

        published = _timestamp("first_published_at", values["first_published_at"])
        retrieved = _timestamp("retrieved_at", values["retrieved_at"])
        available = _timestamp("available_to_model_at", values["available_to_model_at"])
        updated_value = values.get("last_updated_at")
        updated = (
            None if updated_value is None else _timestamp("last_updated_at", updated_value)
        )
        uses = values["requested_uses"]
        if not isinstance(uses, (list, tuple)):
            raise ValueError("requested_uses must be a list or tuple")
        requested_uses = tuple(_enum(SourceUse, "requested_uses", use) for use in uses)
        provider_metadata = _text("metadata_json", values.get("metadata_json", "{}"))
        try:
            parsed_metadata = json.loads(
                provider_metadata, parse_constant=_reject_json_constant
            )
        except json.JSONDecodeError as exc:
            raise ValueError("metadata_json must be valid JSON") from exc
        if not isinstance(parsed_metadata, dict):
            raise ValueError("metadata_json must encode a JSON object")

        source_key = quote(source_id, safe="")
        authority_key = quote(authority_id, safe="")
        jurisdiction_key = quote(jurisdiction, safe="")
        document_key = quote(document_id, safe="")
        root_key = quote(root_document_id, safe="")
        namespace = f"reggov:{source_key}:{authority_key}:{jurisdiction_key}"
        regulator_government_metadata = {
            "source_type": self.source_type.value,
            "authority_id": authority_id,
            "jurisdiction": jurisdiction,
            "document_id": document_id,
            "document_type": document_type,
            "root_document_id": root_document_id,
            "document_version": version,
            "effective_date": effective_date,
        }
        return IngestionEnvelope(
            evidence_id=f"{namespace}:{document_key}:v{version}",
            source_id=source_id,
            source_version_id=source_version_id,
            document_family_id=f"{namespace}:{root_key}",
            evidence_status=_enum(
                EvidenceStatus, "evidence_status", values["evidence_status"]
            ),
            title=_text("title", values["title"]),
            raw_content=raw_content,
            first_published_at=published,
            retrieved_at=retrieved,
            available_to_model_at=available,
            last_updated_at=updated,
            adapter_name=self.adapter_name,
            adapter_version=self.adapter_version,
            requested_uses=requested_uses,
            canonical_url=canonical_url,
            provider_record_id=f"reggov:{authority_key}:{jurisdiction_key}:{document_key}",
            parent_evidence_id=parent_id,
            lineage_relation=relation,
            language=_text("language", values.get("language", "en")),
            metadata_json=json.dumps(
                {
                    "regulator_government": regulator_government_metadata,
                    "provider_metadata_json": provider_metadata,
                },
                sort_keys=True, separators=(",", ":"), ensure_ascii=False,
            ),
        )
