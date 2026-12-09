from app.core.errors import ConflictError, NotFoundError, RejectedError


class LinkNotFoundError(NotFoundError):
    detail = "The survey link does not exist."


class SubjectNotFoundError(NotFoundError):
    detail = "The subject does not exist."


class LinkAssignmentError(RejectedError):
    detail = "A general link has no assigned subject; private and authenticated links need one."


class PrivateSurveyGeneralLinkError(RejectedError):
    detail = "A private survey cannot have a general link."


class LinkSubjectUnreachableError(RejectedError):
    detail = "A link is assigned only to a subject with an email address or an account."


class LinkNoRecipientError(RejectedError):
    detail = "The link has no assigned subject with an email address."


class LinkTokenConflictError(ConflictError):
    detail = "A link token collided; retry the request."


class LinkSurveyNotFoundError(NotFoundError):
    detail = "The survey does not exist."
