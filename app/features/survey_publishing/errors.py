from app.core.errors import ConflictError, NotFoundError, RejectedError


class VersionNotFoundError(NotFoundError):
    detail = "The survey version does not exist."


class VersionNotDraftError(RejectedError):
    detail = "Only a draft version can be published."


class VersionHasNoContentError(RejectedError):
    detail = "A version without content cannot be published."


class VersionAlreadyArchivedError(ConflictError):
    detail = "The survey version is already archived."
