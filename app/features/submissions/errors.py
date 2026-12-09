from app.core.errors import NotFoundError, RejectedError


class ResponseNotFoundError(NotFoundError):
    detail = "The submission does not exist in this survey."


class ExportTooLargeError(RejectedError):
    detail = "Export at most 10000 sessions at a time; select session_ids to narrow the export."
