from app.core.errors import ConflictError, NotFoundError


class AccountNotFoundError(NotFoundError):
    """The token names a user FlowForm has no row for: deleted since the token was issued."""

    detail = "The account does not exist."


class AccountOwnsProjectsError(ConflictError):
    detail = "Delete the projects you own before deleting your account."
