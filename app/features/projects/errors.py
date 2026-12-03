from app.core.errors import ApplicationError, ConflictError, NotFoundError


class ProjectNotFoundError(NotFoundError):
    detail = "The project does not exist."


class ProjectSlugConflictError(ConflictError):
    detail = "A project with this slug already exists."


class ProjectHasSubmissionsError(ConflictError):
    detail = "The project has survey submissions; their responses must be deleted before the project."


class PermissionCatalogueIncompleteError(ApplicationError):
    detail = "The permission catalogue has not been initialized."
