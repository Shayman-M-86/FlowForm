"""Respondent failures, expressed through the application's error categories."""

from app.core.errors import AuthenticationRequiredError, ConflictError, ForbiddenError, NotFoundError, RejectedError


class LinkNotFoundError(NotFoundError):
    detail = "The survey link does not exist."


class LinkInactiveError(ForbiddenError):
    detail = "This link is inactive."


class LinkExpiredError(ForbiddenError):
    detail = "This link has expired."


class LinkAlreadyUsedError(ForbiddenError):
    detail = "This link has already been used."


class LinkAuthRequiredError(AuthenticationRequiredError):
    detail = "This link requires authentication."


class LinkAccountMismatchError(ForbiddenError):
    detail = "This link is assigned to a different account."


class LinkEmailMismatchError(ForbiddenError):
    detail = "A verified account email matching the invitation is required."


class LinkEmailRequiredError(ConflictError):
    detail = "The assigned subject has no email to verify."


class AccountAssociationRequiredError(ConflictError):
    detail = "Associate your account with the assigned subject before continuing."


class SurveyNotPublishedError(NotFoundError):
    detail = "The survey has no published version."


class SurveyNoResponseStoreError(RejectedError):
    detail = "The survey has no response store."


class SubjectChangedError(ConflictError):
    detail = "The respondent's records changed during this request. Try again."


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


class StaleSnapshotError(ConflictError):
    detail = "The snapshot revision is not newer than the stored revision."


class InvalidSnapshotError(RejectedError):
    detail = "The snapshot does not satisfy the survey's answer definitions."
