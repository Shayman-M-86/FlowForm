from app.core.errors import NotFoundError, RejectedError


class MemberNotFoundError(NotFoundError):
    detail = "The project member does not exist."


class MemberRoleNotFoundError(NotFoundError):
    detail = "The project role does not exist."


class MemberSelfActionError(RejectedError):
    detail = "You cannot change or remove your own membership."


class OwnerProtectedError(RejectedError):
    detail = "The owner's membership cannot be changed or removed, and the Owner role cannot be assigned."
