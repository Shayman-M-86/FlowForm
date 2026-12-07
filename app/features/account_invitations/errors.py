from app.core.errors import ConflictError, NotFoundError, RejectedError


class InvitationAccountNotFoundError(NotFoundError):
    """The token names a user FlowForm has no row for: deleted since the token was issued."""

    detail = "The account does not exist."


class InvitationNotFoundError(NotFoundError):
    detail = "The invitation does not exist."


class InvitationNotPendingError(ConflictError):
    detail = "The invitation has already been accepted, declined or revoked."


class AlreadyMemberError(ConflictError):
    detail = "You are already a member of this project."


class EmailNotVerifiedError(RejectedError):
    detail = "Verify your email address first, or open the link in the invitation email."
