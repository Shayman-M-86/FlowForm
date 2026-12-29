from app.core.errors import UnavailableError


class DatabaseUnavailableError(UnavailableError):
    """A required database failed its readiness check."""

    detail = "A required database is unavailable."
