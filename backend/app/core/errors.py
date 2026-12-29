"""Application errors: what went wrong, in the application's own terms.

Application code raises a subclass of one of these categories, defined in the
owning feature's or integration's ``errors.py``:

    class SurveyNotFoundError(NotFoundError):
        detail = "The survey does not exist."

The category says what the failure means; it never says how it is reported.
``app/api/errors.py`` maps each category to an HTTP response in one table, so
a new error needs no wiring and cannot accidentally become a 500.

``detail`` is the message clients see, so keep it safe to show. The exception's
own message (``raise SurveyNotFoundError(f"survey {id}")``) is for logs only
and never reaches a client.

Not application errors, and not raised by application code:
  * malformed input: declare it in the request schema or parameter constraints;
    Litestar rejects it with 400 before the handler runs;
  * missing authentication or permission: the authentication middleware and
    permission guard raise Litestar's 401 and 403.
"""


class ApplicationError(Exception):
    """A failure with no more specific category: reported as a server error."""

    detail = "The request could not be completed."


class NotFoundError(ApplicationError):
    """The resource the request refers to does not exist."""

    detail = "The requested resource does not exist."


class AuthenticationRequiredError(ApplicationError):
    """This operation requires a signed-in person."""

    detail = "Authentication is required."


class ForbiddenError(ApplicationError):
    """The caller cannot access this resource in its current state."""

    detail = "Access is denied."


class ConflictError(ApplicationError):
    """The request conflicts with the resource's current state (e.g. a duplicate)."""

    detail = "The request conflicts with the current state of the resource."


class RejectedError(ApplicationError):
    """A well-formed request that a business rule does not allow."""

    detail = "The request is not allowed."


class UnavailableError(ApplicationError):
    """A dependency the request needs (a database, an external provider) is down."""

    detail = "A required service is unavailable."
