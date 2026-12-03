from app.core.errors import ApplicationError, ConflictError, NotFoundError, RejectedError


class ProjectRoleNotFoundError(NotFoundError):
    detail = "The project role does not exist."


class ProjectRoleNameConflictError(ConflictError):
    detail = "A role with this name already exists in the project."


class SystemRoleProtectedError(RejectedError):
    detail = "System roles cannot be changed or deleted."


class PermissionCatalogueIncompleteError(ApplicationError):
    detail = "The permission catalogue has not been initialized."
