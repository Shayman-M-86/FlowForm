from app.core.errors import ConflictError, NotFoundError


class SessionNotFoundError(NotFoundError):
    detail = "The submission session does not exist."


class SessionExpiredError(ConflictError):
    detail = "The submission session has expired."


class SessionStateError(ConflictError):
    detail = "The session cannot be completed in its current state."


class SnapshotRevisionError(ConflictError):
    detail = "The stored snapshot does not match the requested completion revision."
