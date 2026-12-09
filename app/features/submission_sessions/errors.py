from app.core.errors import ConflictError, ForbiddenError, NotFoundError, RejectedError


class SessionNotFoundError(NotFoundError):
    detail = "The submission session does not exist."


class SessionExpiredError(ConflictError):
    detail = "The submission session has expired."


class SessionStateError(ConflictError):
    detail = "The session cannot be completed in its current state."


class SnapshotRevisionError(ConflictError):
    detail = "The stored snapshot does not match the requested completion revision."


class SurveyUnavailableError(NotFoundError):
    detail = "The survey version or subject access was granted for no longer exists."


class SurveyNoResponseStoreError(RejectedError):
    detail = "The survey has no response store."


class LinkAlreadyUsedError(ForbiddenError):
    detail = "This link has already been used."
