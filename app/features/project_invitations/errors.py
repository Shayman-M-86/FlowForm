from app.core.errors import ConflictError, NotFoundError, RejectedError


class InvitationNotFoundError(NotFoundError):
    detail = "The invitation does not exist."


class InvitationProjectNotFoundError(NotFoundError):
    detail = "The project does not exist."


class InvitationRoleNotFoundError(NotFoundError):
    detail = "The project role does not exist."


class OwnerRoleNotAssignableError(RejectedError):
    detail = "The Owner role cannot be assigned through an invitation."


class AlreadyMemberError(ConflictError):
    detail = "This email address already belongs to a member of the project."


class InvitationAlreadyPendingError(ConflictError):
    detail = "A pending invitation already exists for this email address."


class InvitationNotPendingError(ConflictError):
    detail = "Only a pending invitation can be revoked."
