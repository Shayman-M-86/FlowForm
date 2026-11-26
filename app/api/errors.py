"""How errors become HTTP responses: the only place that decides.

Every error response is RFC 9457 problem details (``application/problem+json``
with ``status``, ``title`` and ``detail``), whoever raised the error:

| Raised                                    | Status                                 |
| ----------------------------------------- | -------------------------------------- |
| ``NotFoundError`` and subclasses          | 404 Not Found                          |
| ``ConflictError`` and subclasses          | 409 Conflict                           |
| ``RejectedError`` and subclasses          | 422 Unprocessable Content              |
| ``UnavailableError`` and subclasses       | 503 Service Unavailable                |
| any other ``ApplicationError``            | 500 Internal Server Error              |
| Litestar's HTTP exceptions                | their own status: invalid input 400,   |
|                                           | authentication 401, guards 403,        |
|                                           | unknown routes 404, wrong method 405   |
| anything else (a bug)                     | 500, with no internal detail           |

Application errors show their class's ``detail``. Server errors never show an
exception's message, only a fixed sentence.

Logging (``log_exception``): client errors and the not found, conflict and
rejected categories are expected outcomes and are not logged as failures.
An unavailable dependency logs one warning line with its cause. Anything
reported as a server error logs its full traceback.
"""

import sys

from litestar import Request, Response
from litestar.exceptions import HTTPException
from litestar.plugins.problem_details import (
    ProblemDetailsConfig,
    ProblemDetailsException,
    ProblemDetailsPlugin,
)
from litestar.status_codes import (
    HTTP_404_NOT_FOUND,
    HTTP_409_CONFLICT,
    HTTP_422_UNPROCESSABLE_ENTITY,
    HTTP_500_INTERNAL_SERVER_ERROR,
    HTTP_503_SERVICE_UNAVAILABLE,
)
from litestar.types import ExceptionHandlersMap, Scope
from litestar.types.protocols import Logger

from app.core.errors import (
    ApplicationError,
    ConflictError,
    NotFoundError,
    RejectedError,
    UnavailableError,
)

# The category table. A raised error takes the entry of its nearest category.
RESPONSES: dict[type[ApplicationError], tuple[int, str]] = {
    NotFoundError: (HTTP_404_NOT_FOUND, "Not Found"),
    ConflictError: (HTTP_409_CONFLICT, "Conflict"),
    RejectedError: (HTTP_422_UNPROCESSABLE_ENTITY, "Unprocessable Content"),
    UnavailableError: (HTTP_503_SERVICE_UNAVAILABLE, "Service Unavailable"),
    ApplicationError: (HTTP_500_INTERNAL_SERVER_ERROR, "Internal Server Error"),
}
UNEXPECTED_DETAIL = "An unexpected error occurred."


def response_for(error: ApplicationError) -> tuple[int, str]:
    category = next(cls for cls in type(error).__mro__ if cls in RESPONSES)
    return RESPONSES[category]


def application_error(error: ApplicationError) -> ProblemDetailsException:
    status, title = response_for(error)
    return ProblemDetailsException(status_code=status, title=title, detail=error.detail)


def unexpected_error(request: Request, _: Exception) -> Response:
    """Anything that is neither an application error nor an HTTP exception."""
    return ProblemDetailsException(
        status_code=HTTP_500_INTERNAL_SERVER_ERROR,
        title="Internal Server Error",
        detail=UNEXPECTED_DETAIL,
    ).to_response(request)


def problem_details_plugin() -> ProblemDetailsPlugin:
    return ProblemDetailsPlugin(
        ProblemDetailsConfig(
            # Litestar's own HTTP exceptions (400, 401, 403, 404, ...).
            enable_for_all_http_exceptions=True,
            # Every application error, by its nearest category in RESPONSES.
            exception_to_problem_detail_map={ApplicationError: application_error},
        )
    )


def exception_handlers() -> ExceptionHandlersMap:
    # More specific handlers win, so HTTP and application errors keep theirs.
    return {Exception: unexpected_error}


def log_exception(logger: Logger, scope: Scope, traceback: list[str]) -> None:
    """Litestar's exception logging hook: called for every raised exception."""
    error = sys.exception()
    where = f"{scope.get('method', '')} {scope.get('path', '')}".strip()
    if isinstance(error, HTTPException):
        status = error.status_code
    elif isinstance(error, ApplicationError):
        status = response_for(error)[0]
    else:
        status = HTTP_500_INTERNAL_SERVER_ERROR
    if status < HTTP_500_INTERNAL_SERVER_ERROR:
        return  # an expected outcome, not a failure
    if isinstance(error, UnavailableError):
        cause = error.__cause__ or error
        logger.warning(
            "%s: %s (%s: %s)", where, error.detail, type(cause).__name__, cause
        )
        return
    # Litestar's own wording, with the exception attached for log exporters.
    logger.exception(
        "Uncaught exception (connection_type=%s, path=%r):",
        scope["type"],
        scope["path"],
    )
