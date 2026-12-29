from app.core.errors import ConflictError, NotFoundError, RejectedError, UnavailableError


class SurveyNotFoundError(NotFoundError):
    detail = "The survey does not exist."


class SurveySlugConflictError(ConflictError):
    detail = "A survey with this public slug already exists."


class SurveyVisibilitySlugError(RejectedError):
    detail = "A general survey needs a public slug, and only a general survey may have one."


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


class VersionAlreadyArchivedError(ConflictError):
    detail = "The survey version is already archived."


class LinkNotFoundError(NotFoundError):
    detail = "The survey link does not exist."


class SubjectNotFoundError(NotFoundError):
    detail = "The subject does not exist."


class LinkSubjectUnreachableError(RejectedError):
    detail = "An authenticated assignment requires a subject with an email address or an account."


class LinkNoRecipientError(RejectedError):
    detail = "The link has no assigned subject with an email address."


class SurveyGenerationUnavailableError(UnavailableError):
    detail = "Survey generation is not configured."


class SurveyGenerationFailedError(UnavailableError):
    detail = "The survey generation provider could not produce a valid draft."


class LinkInUseError(ConflictError):
    detail = "A link with submission history cannot be deleted or reassigned. Deactivate it instead."
