"""Core contracts and storage for the causal investment intelligence engine."""

from .contracts import (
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
)
from .repository import IngestionPolicyError, SQLiteResearchRepository
from .ingestion import IngestionService
from .adapters import (
    CompanyIRIngestionAdapter,
    IngestionAdapter,
    NewsProviderIngestionAdapter,
    RegulatorIngestionAdapter,
    SECIngestionAdapter,
)

__all__ = [
    "CausalEdge",
    "CompanyIRIngestionAdapter",
    "EvidenceRecord",
    "EvidenceStatus",
    "Event",
    "Forecast",
    "Horizon",
    "IngestionEnvelope",
    "IngestionAdapter",
    "IngestionPolicyError",
    "IngestionService",
    "LicenseClass",
    "LineageRelation",
    "NewsProviderIngestionAdapter",
    "RegulatorIngestionAdapter",
    "SECIngestionAdapter",
    "Scenario",
    "SourceDefinition",
    "SourceTier",
    "SourceType",
    "SourceUse",
    "SQLiteResearchRepository",
]
