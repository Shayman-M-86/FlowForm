from app.core.errors import ConflictError, NotFoundError, RejectedError


class VersionNotFoundError(NotFoundError):
    detail = "The survey version does not exist."


class VersionNotDraftError(RejectedError):
    detail = "Only a draft version can be edited."


class RevisionConflictError(ConflictError):
    detail = "The version was saved since the editor read it; reload it and apply the change again."
