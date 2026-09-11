from __future__ import annotations

from .contracts import IngestionEnvelope
from .repository import AppendResult, SQLiteResearchRepository


class IngestionService:
    """Persist already-retrieved content under its declared source policy.

    The repository keeps policy checks, deduplication, evidence, and ingestion
    provenance within one transaction. This service does not retrieve content,
    infer timestamps or document families, or interpret license text.
    """

    def __init__(self, repository: SQLiteResearchRepository) -> None:
        self._repository = repository

    def ingest(self, envelope: IngestionEnvelope) -> AppendResult:
        """Return the canonical evidence ID; preserve exact successful retries."""
        return self._repository.append_ingestion(envelope)
