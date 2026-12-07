from app.core.errors import ApplicationError, ConflictError, NotFoundError


class SurveyRoleNotFoundError(NotFoundError):
    detail = "The survey role does not exist."


class SurveyRoleNameConflictError(ConflictError):
    detail = "A survey role with this name already exists in the project."


class PermissionCatalogueIncompleteError(ApplicationError):
    detail = "The permission catalogue has not been initialized."
