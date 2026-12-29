from app.core.errors import UnavailableError


class EmailNotConfiguredError(UnavailableError):
    """Sending is disabled: no sender address is configured."""

    detail = "Sending email is not configured."


class EmailSendError(UnavailableError):
    """SES refused the message or could not be reached."""

    detail = "The email could not be sent."
