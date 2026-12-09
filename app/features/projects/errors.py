from app.core.errors import ApplicationError, ConflictError, NotFoundError, RejectedError


class ProjectNotFoundError(NotFoundError):
    detail = "The project does not exist."


class ProjectSlugConflictError(ConflictError):
    detail = "A project with this slug already exists."


class ProjectHasSubmissionsError(ConflictError):
    detail = "The project has survey submissions; their responses must be deleted before the project."


class PermissionCatalogueIncompleteError(ApplicationError):
    detail = "The permission catalogue has not been initialized."


class ProjectRoleNotFoundError(NotFoundError):
    detail = "The project role does not exist."


class ProjectRoleNameConflictError(ConflictError):
    detail = "A role with this name already exists in the project."


class SystemRoleProtectedError(RejectedError):
    detail = "System roles cannot be changed or deleted."


class MemberNotFoundError(NotFoundError):
    detail = "The project member does not exist."


class MemberSelfActionError(RejectedError):
    detail = "You cannot change or remove your own membership."


class OwnerProtectedError(RejectedError):
    detail = "The owner's membership cannot be changed or removed, and the Owner role cannot be assigned."


class InvitationNotFoundError(NotFoundError):
    detail = "The invitation does not exist."


class OwnerRoleNotAssignableError(RejectedError):
    detail = "The Owner role cannot be assigned through an invitation."


class InviteeAlreadyMemberError(ConflictError):
    detail = "This email address already belongs to a member of the project."


class InvitationAlreadyPendingError(ConflictError):
    detail = "A pending invitation already exists for this email address."


class InvitationNotRevocableError(ConflictError):
    detail = "Only a pending invitation can be revoked."


class SurveyNotFoundError(NotFoundError):
    detail = "The survey does not exist."


class SurveyRoleNotFoundError(NotFoundError):
    detail = "The survey role does not exist."


class SurveyRoleNameConflictError(ConflictError):
    detail = "A survey role with this name already exists in the project."


class SurveyMemberNotFoundError(NotFoundError):
    detail = "The member has no role on this survey."
