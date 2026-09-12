"""Offline normalization of supplied company releases and explicit revisions."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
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
    "source_id", "source_version_id", "issuer_id", "release_id", "canonical_url",
    "title", "evidence_status", "first_published_at", "retrieved_at",
    "available_to_model_at", "requested_uses",
})
_OPTIONAL = frozenset({
    "last_updated_at", "language", "metadata_json", "document_version",
    "root_release_id", "parent_evidence_id", "lineage_relation",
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


class CompanyIRAdapter:
    """Normalize supplied release metadata without retrieval or content parsing.

    Issuer/release identities, timestamps, status, policy, uses, and revision links
    are explicit caller declarations. No entity resolution or source-authenticity
    inference is performed. See docs/company_ir_adapter.md for the input format.
    """

    __slots__ = ()

    @property
    def source_type(self) -> Literal[SourceType.COMPANY_IR]:
        return SourceType.COMPANY_IR

    @property
    def adapter_name(self) -> str:
        return "company-ir"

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
                f"invalid company IR metadata keys: missing={sorted(missing)}, "
                f"unknown={sorted(unknown)}"
            )

        source_id = _text("source_id", values["source_id"])
        source_version_id = _text("source_version_id", values["source_version_id"])
        issuer_id = _text("issuer_id", values["issuer_id"])
        release_id = _text("release_id", values["release_id"])
        canonical_url = _canonical_url(values["canonical_url"])
        version = values.get("document_version", 1)
        if not isinstance(version, int) or isinstance(version, bool) or version < 1:
            raise ValueError("document_version must be a positive integer")
        root_release_id = _text(
            "root_release_id", values.get("root_release_id", release_id)
        )
        parent = values.get("parent_evidence_id")
        parent_id = None if parent is None else _text("parent_evidence_id", parent)
        relation_value = values.get("lineage_relation")
        relation = (
            None if relation_value is None
            else _enum(LineageRelation, "lineage_relation", relation_value)
        )
        if root_release_id != release_id and (parent_id is None or relation is None):
            raise ValueError(
                "a different root release requires explicit parent and lineage relation"
            )
        if root_release_id == release_id and version == 1 and parent_id is not None:
            raise ValueError("an initial root release cannot have a parent")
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
        issuer_key = quote(issuer_id, safe="")
        release_key = quote(release_id, safe="")
        root_key = quote(root_release_id, safe="")
        company_ir_metadata = {
            "issuer_id": issuer_id,
            "release_id": release_id,
            "document_version": version,
            "root_release_id": root_release_id,
        }
        return IngestionEnvelope(
            evidence_id=f"ir:{source_key}:{issuer_key}:{release_key}:v{version}",
            source_id=source_id,
            source_version_id=source_version_id,
            document_family_id=f"ir:{source_key}:{issuer_key}:{root_key}",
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
            provider_record_id=f"ir:{issuer_key}:{release_key}",
            parent_evidence_id=parent_id,
            lineage_relation=relation,
            language=_text("language", values.get("language", "en")),
            metadata_json=json.dumps(
                {"company_ir": company_ir_metadata, "provider_metadata_json": provider_metadata},
                sort_keys=True, separators=(",", ":"), ensure_ascii=False,
            ),
        )
