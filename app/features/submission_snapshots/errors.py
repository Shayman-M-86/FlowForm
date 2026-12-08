from app.core.errors import ConflictError, RejectedError


class StaleSnapshotError(ConflictError):
    detail = "The snapshot revision is not newer than the stored revision."


class InvalidSnapshotError(RejectedError):
    detail = "The snapshot does not satisfy the survey's answer definitions."
