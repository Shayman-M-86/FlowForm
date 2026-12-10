from app.core.errors import ConflictError, NotFoundError, RejectedError, UnavailableError


class SurveyNotFoundError(NotFoundError):
    detail = "The survey does not exist."


class SurveySlugConflictError(ConflictError):
    detail = "A survey with this public slug already exists."


class SurveyVisibilitySlugError(RejectedError):
    detail = "A public survey needs a public slug, and only a public survey may have one."


class SurveyHasSubmissionsError(ConflictError):
    detail = "The survey has submissions; their responses must be deleted before the survey."


class VersionNotFoundError(NotFoundError):
    detail = "The survey version does not exist."


class VersionNotDraftError(RejectedError):
    detail = "Only a draft version can be edited."


class RevisionConflictError(ConflictError):
    detail = "The version was saved since the editor read it; reload it and apply the change again."


class VersionNotPublishableError(RejectedError):
    detail = "Only a draft version can be published."


class VersionHasNoContentError(RejectedError):
    detail = "A version without content cannot be published."


class VersionTooLargeToSubmitError(RejectedError):
    detail = "The version's answer definitions exceed the submission limit; reduce its fields or options before publishing."


class VersionAlreadyArchivedError(ConflictError):
    detail = "The survey version is already archived."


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


class SurveyGenerationUnavailableError(UnavailableError):
    detail = "Survey generation is not configured."


class SurveyGenerationFailedError(UnavailableError):
    detail = "The survey generation provider could not produce a valid draft."
