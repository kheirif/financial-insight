class RepositoryError(RuntimeError):
    """Base class for repository failures."""


class ImmutableRecordConflict(RepositoryError):
    """An identifier already exists with a different immutable payload."""


class ReferentialIntegrityError(RepositoryError):
    """A record references an entity that has not been persisted."""


class PointInTimeIntegrityError(RepositoryError):
    """A record attempts to use information unavailable at its cutoff."""


class IngestionPolicyError(RepositoryError):
    """A source policy does not authorize the requested ingestion."""
