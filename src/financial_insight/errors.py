"""Project-specific exception types."""


class FinancialInsightError(Exception):
    """Base class for project exceptions."""


class ValidationError(FinancialInsightError, ValueError):
    """Raised when a domain object violates a declared contract."""


class ImmutableConflictError(FinancialInsightError):
    """Raised when an immutable identity is reused with different content."""


class RelationError(FinancialInsightError):
    """Raised when an evidence-lineage relation is invalid."""


class RepositoryClosedError(FinancialInsightError):
    """Raised when an operation is attempted on a closed repository."""
