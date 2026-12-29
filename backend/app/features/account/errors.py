from app.core.errors import ConflictError, NotFoundError, RejectedError


class AccountNotFoundError(NotFoundError):
    """The token names a user FlowForm has no row for: deleted since the token was issued."""

    detail = "The account does not exist."


class AccountOwnsProjectsError(ConflictError):
    detail = "Delete the projects you own before deleting your account."


class InvitationUnavailableError(ConflictError):
    detail = "The invitation is not available."


class AlreadyMemberError(ConflictError):
    detail = "You are already a member of this project."


class EmailNotVerifiedError(RejectedError):
    detail = "Verify your email address first, or open the link in the invitation email."
