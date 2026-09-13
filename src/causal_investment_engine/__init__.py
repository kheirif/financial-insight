"""Core contracts and storage for the causal investment intelligence engine."""

from .article_families import (
    ArticleFamily,
    ArticleFamilyService,
    ArticleRelationship,
    ArticleRelationshipRetraction,
    ArticleRelationType,
)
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
from .sec_filings import SECFilingAdapter
from .company_ir import CompanyIRAdapter
from .regulator_government import RegulatorGovernmentAdapter
from .news import NewsProviderAdapter
from .claims import ClaimExtractionService, EvidenceSpan, StructuredClaim
from .entities import (
    ClaimMention, EntityDefinition, EntityResolutionService, EntityType, MentionStatus,
)
from .adapters import (
    CompanyIRIngestionAdapter,
    IngestionAdapter,
    NewsProviderIngestionAdapter,
    RegulatorIngestionAdapter,
    SECIngestionAdapter,
)

__all__ = [
    "ArticleFamily",
    "ArticleFamilyService",
    "ArticleRelationship",
    "ArticleRelationshipRetraction",
    "ArticleRelationType",
    "CausalEdge",
    "ClaimExtractionService",
    "ClaimMention",
    "CompanyIRAdapter",
    "CompanyIRIngestionAdapter",
    "EvidenceRecord",
    "EvidenceSpan",
    "EntityDefinition",
    "EntityResolutionService",
    "EntityType",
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
    "MentionStatus",
    "NewsProviderAdapter",
    "NewsProviderIngestionAdapter",
    "RegulatorGovernmentAdapter",
    "RegulatorIngestionAdapter",
    "SECIngestionAdapter",
    "SECFilingAdapter",
    "Scenario",
    "SourceDefinition",
    "SourceTier",
    "SourceType",
    "SourceUse",
    "StructuredClaim",
    "SQLiteResearchRepository",
]
