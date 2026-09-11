"""Offline normalization of primary SEC filing documents and explicit revisions."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime, timezone
from enum import Enum
import json
import re
from typing import Literal, TypeVar
from urllib.parse import quote

from .contracts import (
    EvidenceStatus,
    IngestionEnvelope,
    LineageRelation,
    SourceType,
    SourceUse,
)


_REQUIRED = frozenset({
    "source_id", "source_version_id", "cik", "accession_number",
    "primary_document", "form", "title", "evidence_status",
    "first_published_at", "retrieved_at", "available_to_model_at", "requested_uses",
})
_OPTIONAL = frozenset({
    "last_updated_at", "language", "metadata_json", "document_version",
    "root_accession_number", "root_primary_document", "parent_evidence_id",
    "lineage_relation", "filing_date", "acceptance_datetime",
})
_FORMS = frozenset({"10-K", "10-K/A", "10-Q", "10-Q/A", "8-K", "8-K/A"})
_EnumValue = TypeVar("_EnumValue", bound=Enum)


def _text(name: str, value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be non-empty text")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError(f"{name} must be UTF-8-encodable text") from exc
    return value


def _cik(value: object) -> str:
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,10}", value):
        number = int(value)
    elif isinstance(value, int) and not isinstance(value, bool):
        number = value
    else:
        raise ValueError("cik must be a positive integer or 1-10 ASCII digits")
    if not 1 <= number <= 9_999_999_999:
        raise ValueError("cik must be between 1 and 9999999999")
    return f"{number:010d}"


def _accession(name: str, value: object) -> str:
    text = _text(name, value)
    if re.fullmatch(r"[0-9]{10}-[0-9]{2}-[0-9]{6}", text):
        return text
    if re.fullmatch(r"[0-9]{18}", text):
        return f"{text[:10]}-{text[10:12]}-{text[12:]}"
    raise ValueError(f"{name} must contain 18 ASCII digits, optionally in 10-2-6 form")


def _document(name: str, value: object) -> str:
    text = _text(name, value)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", text) or ".." in text:
        raise ValueError(f"{name} must be a plain ASCII document basename")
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


def _optional_timestamp(name: str, value: object) -> datetime | None:
    return None if value is None else _timestamp(name, value)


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


class SECFilingAdapter:
    """Normalize supplied filing metadata without retrieving or parsing content.

    Supports primary 10-K, 10-Q, and 8-K documents and their /A amendments.
    Publication and knowledge times, status, source policy, uses, and revision
    links are caller declarations. SEC filing/acceptance dates never substitute
    for those timestamps. See docs/sec_filing_adapter.md for the metadata format.
    """

    __slots__ = ()

    @property
    def source_type(self) -> Literal[SourceType.SEC_FILING]:
        return SourceType.SEC_FILING

    @property
    def adapter_name(self) -> str:
        return "sec-filing"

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
                f"invalid SEC metadata keys: missing={sorted(missing)}, "
                f"unknown={sorted(unknown)}"
            )

        source_id = _text("source_id", values["source_id"])
        source_version_id = _text("source_version_id", values["source_version_id"])
        cik = _cik(values["cik"])
        accession = _accession("accession_number", values["accession_number"])
        document = _document("primary_document", values["primary_document"])
        form = _text("form", values["form"])
        if form not in _FORMS:
            raise ValueError("form must be 10-K, 10-Q, 8-K, or their /A amendments")
        version = values.get("document_version", 1)
        if not isinstance(version, int) or isinstance(version, bool) or version < 1:
            raise ValueError("document_version must be a positive integer")

        has_root = "root_accession_number" in values
        if has_root != ("root_primary_document" in values):
            raise ValueError(
                "root_accession_number and root_primary_document are required together"
            )
        root_accession = _accession(
            "root_accession_number", values.get("root_accession_number", accession)
        )
        root_document = _document(
            "root_primary_document", values.get("root_primary_document", document)
        )
        parent = values.get("parent_evidence_id")
        parent_id = None if parent is None else _text("parent_evidence_id", parent)
        relation_value = values.get("lineage_relation")
        relation = (
            None if relation_value is None
            else _enum(LineageRelation, "lineage_relation", relation_value)
        )
        if form.endswith("/A"):
            if not has_root or parent_id is None or relation is None:
                raise ValueError(
                    "amendments require explicit root identity, parent, and lineage relation"
                )
            if root_accession == accession:
                raise ValueError("an amendment must name a different original accession")
        else:
            if (root_accession, root_document) != (accession, document):
                raise ValueError("an unamended filing must use its own root identity")
            if version == 1 and parent_id is not None:
                raise ValueError("an unamended initial document cannot have a parent")
        if version > 1 and (parent_id is None or relation is None):
            raise ValueError(
                "document_version above 1 requires explicit parent and lineage relation"
            )

        published = _timestamp("first_published_at", values["first_published_at"])
        retrieved = _timestamp("retrieved_at", values["retrieved_at"])
        available = _timestamp("available_to_model_at", values["available_to_model_at"])
        updated = _optional_timestamp("last_updated_at", values.get("last_updated_at"))
        accepted = _optional_timestamp(
            "acceptance_datetime", values.get("acceptance_datetime")
        )
        if accepted is not None and accepted > retrieved:
            raise ValueError("acceptance_datetime cannot follow retrieved_at")
        filing_date = values.get("filing_date")
        if filing_date is not None:
            if not isinstance(filing_date, str) or not re.fullmatch(
                r"[0-9]{4}-[0-9]{2}-[0-9]{2}", filing_date
            ):
                raise ValueError("filing_date must be a YYYY-MM-DD date string")
            try:
                date.fromisoformat(filing_date)
            except ValueError as exc:
                raise ValueError("filing_date must be a valid calendar date") from exc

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
        family_id = f"sec:{source_key}:{cik}:{root_accession}:{root_document}"
        evidence_id = f"sec:{source_key}:{cik}:{accession}:{document}:v{version}"
        sec_metadata = {
            "cik": cik,
            "accession_number": accession,
            "primary_document": document,
            "form": form,
            "document_version": version,
            "root_accession_number": root_accession,
            "root_primary_document": root_document,
            "filing_date": filing_date,
            "acceptance_datetime": (
                None if accepted is None else accepted.isoformat(timespec="microseconds")
            ),
        }
        return IngestionEnvelope(
            evidence_id=evidence_id,
            source_id=source_id,
            source_version_id=source_version_id,
            document_family_id=family_id,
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
            canonical_url=(
                f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/"
                f"{accession.replace('-', '')}/{document}"
            ),
            provider_record_id=f"sec:{cik}:{accession}:{document}",
            parent_evidence_id=parent_id,
            lineage_relation=relation,
            language=_text("language", values.get("language", "en")),
            metadata_json=json.dumps(
                {"sec": sec_metadata, "provider_metadata_json": provider_metadata},
                sort_keys=True, separators=(",", ":"), ensure_ascii=False,
            ),
        )
