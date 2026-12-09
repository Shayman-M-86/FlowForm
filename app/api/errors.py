"""How errors become HTTP responses: the only place that decides.

Every error response is RFC 9457 problem details (``application/problem+json``
with ``status``, ``title`` and ``detail``), whoever raised the error:

| Raised                                    | Status                                 |
| ----------------------------------------- | -------------------------------------- |
| ``AuthenticationRequiredError``           | 401 Unauthorized                       |
| ``ForbiddenError``                         | 403 Forbidden                          |
| ``NotFoundError`` and subclasses          | 404 Not Found                          |
| ``ConflictError`` and subclasses          | 409 Conflict                           |
| ``RejectedError`` and subclasses          | 422 Unprocessable Content              |
| ``UnavailableError`` and subclasses       | 503 Service Unavailable                |
| any other ``ApplicationError``            | 500 Internal Server Error              |
| Litestar's HTTP exceptions                | their own status: invalid input 400,   |
|                                           | authentication 401, guards 403,        |
|                                           | unknown routes 404, wrong method 405   |
| anything else (a bug)                     | 500, with no internal detail           |

``EXCEPTION_HANDLERS`` is that table. Litestar picks the entry of a raised
error's nearest class, and each handler both renders and logs its category,
so nothing decides the class twice.

Application errors show their class's ``detail``. Server errors never show an
exception's message, only a fixed sentence.

Logging: client errors and the not found, conflict and rejected categories are
expected outcomes and are not logged as failures. An unavailable dependency
logs one warning line with its cause. Anything reported as a server error logs
its full traceback.
"""

import logging
from functools import partial
from http import HTTPStatus

from litestar import Request, Response
from litestar.exceptions import HTTPException
from litestar.plugins.problem_details import ProblemDetailsException
from litestar.status_codes import (
    HTTP_404_NOT_FOUND,
    HTTP_409_CONFLICT,
    HTTP_422_UNPROCESSABLE_ENTITY,
    HTTP_500_INTERNAL_SERVER_ERROR,
    HTTP_503_SERVICE_UNAVAILABLE,
)
from litestar.types import ExceptionHandlersMap

from app.core.errors import (
    ApplicationError,
    AuthenticationRequiredError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    RejectedError,
    UnavailableError,
)

logger = logging.getLogger(__name__)

UNEXPECTED_DETAIL = "An unexpected error occurred."


def log_failure(request: Request, error: Exception) -> None:
    # Litestar's own wording, with the exception attached for log exporters.
    logger.error(
        "Uncaught exception (connection_type=%s, path=%r):",
        request.scope["type"],
        request.url.path,
        exc_info=error,
    )


# flowcheck: ignore[FF-C-007] one handler per category is how Litestar dispatches by class (FF-R8-007); these handlers are the response table
def expected_outcome(request: Request, error: ApplicationError, *, status: int, title: str, headers: dict[str, str] | None = None) -> Response:
    """Expected application outcomes retain their category's status and message."""
    return ProblemDetailsException(status_code=status, title=title, detail=error.detail, headers=headers).to_response(request)


def unavailable(request: Request, error: UnavailableError) -> Response:
    cause = error.__cause__ or error
    logger.warning("%s %s: %s (%s: %s)", request.method, request.url.path, error.detail, type(cause).__name__, cause)
    return ProblemDetailsException(
        status_code=HTTP_503_SERVICE_UNAVAILABLE,
        title="Service Unavailable",
        detail=error.detail,
    ).to_response(request)


def application_failure(request: Request, error: ApplicationError) -> Response:
    """An application error with no more specific category."""
    log_failure(request, error)
    return ProblemDetailsException(
        status_code=HTTP_500_INTERNAL_SERVER_ERROR,
        title="Internal Server Error",
        detail=error.detail,
    ).to_response(request)


def http_error(request: Request, error: HTTPException) -> Response:
    """Litestar's own exceptions keep their status, headers and extra fields.

    Like every other response, ``title`` is the status's standard phrase and
    ``detail`` explains this occurrence.
    """
    if error.status_code >= HTTP_500_INTERNAL_SERVER_ERROR:
        log_failure(request, error)
    return ProblemDetailsException(
        status_code=error.status_code,
        title=HTTPStatus(error.status_code).phrase,
        detail=error.detail,
        extra=error.extra,
        headers=error.headers,
    ).to_response(request)


def unexpected_error(request: Request, error: Exception) -> Response:
    """Anything that is neither an application error nor an HTTP exception."""
    log_failure(request, error)
    return ProblemDetailsException(
        status_code=HTTP_500_INTERNAL_SERVER_ERROR,
        title="Internal Server Error",
        detail=UNEXPECTED_DETAIL,
    ).to_response(request)


EXCEPTION_HANDLERS: ExceptionHandlersMap = {
    AuthenticationRequiredError: partial(expected_outcome, status=401, title="Unauthorized", headers={"WWW-Authenticate": "Bearer"}),
    ForbiddenError: partial(expected_outcome, status=403, title="Forbidden"),
    NotFoundError: partial(expected_outcome, status=HTTP_404_NOT_FOUND, title="Not Found"),
    ConflictError: partial(expected_outcome, status=HTTP_409_CONFLICT, title="Conflict"),
    RejectedError: partial(expected_outcome, status=HTTP_422_UNPROCESSABLE_ENTITY, title="Unprocessable Content"),
    UnavailableError: unavailable,
    ApplicationError: application_failure,
    HTTPException: http_error,
    Exception: unexpected_error,
}
