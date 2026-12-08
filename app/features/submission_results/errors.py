from app.core.errors import NotFoundError


class ResponseNotFoundError(NotFoundError):
    detail = "The submission does not exist in this survey."
