from app.core.errors import NotFoundError


class InvalidInvitationError(NotFoundError):
    """Unsigned, altered, or not an invitation: answered as a missing link."""

    detail = "The survey link does not exist."
