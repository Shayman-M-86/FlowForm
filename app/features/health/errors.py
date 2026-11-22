from app.core.errors import ApplicationError


class DatabaseUnavailableError(ApplicationError):
    """A required database failed its readiness check."""
