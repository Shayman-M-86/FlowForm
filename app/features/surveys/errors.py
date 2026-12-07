from app.core.errors import ConflictError, NotFoundError, RejectedError


class SurveyNotFoundError(NotFoundError):
    detail = "The survey does not exist."


class SurveySlugConflictError(ConflictError):
    detail = "A survey with this public slug already exists."


class SurveyVisibilitySlugError(RejectedError):
    detail = "A public survey needs a public slug, and only a public survey may have one."


class SurveyHasSubmissionsError(ConflictError):
    detail = "The survey has submissions; their responses must be deleted before the survey."
