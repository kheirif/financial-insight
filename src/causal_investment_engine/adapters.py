"""Interfaces for deterministic normalization of already-retrieved documents.

Adapters receive UTF-8-encodable text and provider metadata from their caller.
They must preserve the text, supply stable source and document-family identities,
and return a validated envelope with explicit retrieval/model-availability times.
They must not fetch content, read credentials, persist records, or infer source
permissions. The ingestion service performs permission checks and persistence.

Only interfaces are provided here. Implementations must document their accepted
metadata fields and be deterministic for the same content, metadata, and adapter
version. Category protocols support static typing; runtime protocol checks test
structure only and do not validate category values or adapter behavior.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal, Protocol, runtime_checkable

from .contracts import IngestionEnvelope, SourceType


@runtime_checkable
class IngestionAdapter(Protocol):
    """Normalize an already-retrieved document without performing I/O."""

    @property
    def source_type(self) -> SourceType:
        """Classify the source whose provider metadata this adapter accepts."""
        ...

    @property
    def adapter_name(self) -> str:
        """Stable adapter identity, also carried by every returned envelope."""
        ...

    @property
    def adapter_version(self) -> str:
        """Version of the normalization rules used for the returned envelope."""
        ...

    def to_envelope(
        self, raw_content: str, *, metadata: Mapping[str, object]
    ) -> IngestionEnvelope:
        """Preserve content and normalize supplied metadata into an envelope.

        Preserve the caller's inputs. Do not read the current time or substitute
        publication time for retrieval or model availability. The caller must
        provide the stable source-policy and document-version identities needed
        by the adapter's documented metadata contract.
        """
        ...


class SECIngestionAdapter(IngestionAdapter, Protocol):
    @property
    def source_type(self) -> Literal[SourceType.SEC_FILING]:
        ...


class CompanyIRIngestionAdapter(IngestionAdapter, Protocol):
    @property
    def source_type(self) -> Literal[SourceType.COMPANY_IR]:
        ...


class RegulatorIngestionAdapter(IngestionAdapter, Protocol):
    @property
    def source_type(self) -> Literal[SourceType.REGULATOR, SourceType.GOVERNMENT]:
        ...


class NewsProviderIngestionAdapter(IngestionAdapter, Protocol):
    @property
    def source_type(self) -> Literal[SourceType.NEWS_PROVIDER]:
        ...
