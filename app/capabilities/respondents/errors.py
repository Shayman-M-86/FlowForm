"""Link access failures, expressed through the application's error categories."""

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


class LinkAssignmentRequiredError(RejectedError):
    detail = "This link needs an assigned subject."


class LinkVerificationRequiredError(ForbiddenError):
    detail = "Verify the assigned account before using this link."


class LinkAccountMismatchError(ForbiddenError):
    detail = "This link is assigned to a different account."


class LinkEmailMismatchError(ForbiddenError):
    detail = "The account email does not match the assigned subject's email."


class LinkEmailRequiredError(ConflictError):
    detail = "The assigned subject has no email to verify."


class PrivateSurveyGeneralLinkError(ForbiddenError):
    detail = "A private survey requires an assigned link."


class SurveyNotPublishedError(NotFoundError):
    detail = "The survey has no published version."


class SurveyNoResponseStoreError(RejectedError):
    detail = "The survey has no response store."


class SubjectResolutionError(ConflictError):
    detail = "The assigned subject cannot be resolved."


class SubjectChangedError(ConflictError):
    detail = "The respondent's records changed during this request. Try again."
