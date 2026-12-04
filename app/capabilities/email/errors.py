from app.core.errors import UnavailableError


class EmailSendError(UnavailableError):
    """SES refused the message or could not be reached."""

    detail = "The email could not be sent."
