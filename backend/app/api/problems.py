"""OpenAPI documentation for error responses, derived from each route: routes declare nothing.

Every error the API sends is RFC 9457 problem details (``app/api/errors.py``).
``error_responses`` documents them for an operation from facts Litestar already
holds about the route; ``app/api/openapi.py`` applies it to every route:

| The route                                        | Documented                    |
| ------------------------------------------------ | ----------------------------- |
| takes parameters or a body                       | 400 ``ValidationProblem``     |
| takes a body                                     | 413 ``ProblemDetails``        |
| authenticates (not ``exclude_from_auth``)        | 401 ``ProblemDetails``        |
| has guards                                       | 403 ``ProblemDetails``        |
| always                                           | ``default`` ``ProblemDetails``|

``default`` stands for every other status (404, 409, 422, 503, 500): the
application's error categories, which a client tells apart by status. A route
that documents a status itself keeps its own entry.

Litestar's ``raises=`` is not used: it documents Litestar's default
``{status_code, detail, extra}`` body, which this API never sends.
"""

from http import HTTPStatus
from typing import Literal, cast

from litestar._kwargs import KwargsModel
from litestar.handlers import HTTPRouteHandler
from litestar.openapi import ResponseSpec
from pydantic import BaseModel

from app.api.middleware.authentication import authenticates

MEDIA_TYPE = "application/problem+json"
# OpenAPI's catch-all response key. Litestar types response keys as statuses but
# writes them with str(), so the string passes through unchanged.
DEFAULT = cast(int, "default")
DEFAULT_DESCRIPTION = "Any other error: the status says which (404, 409, 422, 503, 500)."


class ProblemDetails(BaseModel):
    """An error response (RFC 9457). ``title`` is the status's standard phrase; ``detail`` explains this occurrence."""

    status: int
    title: str
    detail: str


class InvalidField(BaseModel):
    """One input that failed validation.

    ``source`` says where it was sent. ``key`` names it: a parameter's name, or
    the dotted path into the request body (``answers.0.field_uuid``); a failure
    of the body as a whole (missing, malformed, not an object) has no key.
    ``source`` is absent only when a required parameter was missing.
    """

    message: str
    key: str | None = None
    source: Literal["body", "path", "query", "header", "cookie"] | None = None


class ValidationProblem(ProblemDetails):
    """Input that failed validation, with each failure under ``extra``: always at least one."""

    extra: list[InvalidField]


def problem(model: type[ProblemDetails], description: str) -> ResponseSpec:
    return ResponseSpec(data_container=model, generate_examples=False, description=description, media_type=MEDIA_TYPE)


def error_responses(handler: HTTPRouteHandler, kwargs_model: KwargsModel) -> dict[int, ResponseSpec]:
    """The errors Litestar and the authentication middleware can send before this handler runs, and ``default``."""
    has_body = "data" in kwargs_model.expected_reserved_kwargs
    has_parameters = bool(
        kwargs_model.expected_path_params
        or kwargs_model.expected_query_params
        or kwargs_model.expected_header_params
        or kwargs_model.expected_cookie_params
    )
    responses: dict[int, ResponseSpec] = {}
    if has_body or has_parameters:
        responses[HTTPStatus.BAD_REQUEST] = problem(ValidationProblem, "Invalid input: each failure is listed under extra.")
    if has_body:
        responses[HTTPStatus.REQUEST_ENTITY_TOO_LARGE] = problem(ProblemDetails, "The request body is too large.")
    if authenticates(handler):
        responses[HTTPStatus.UNAUTHORIZED] = problem(ProblemDetails, "A missing or invalid bearer token.")
    if handler.resolve_guards():
        responses[HTTPStatus.FORBIDDEN] = problem(ProblemDetails, "The caller may not perform this operation.")
    responses[DEFAULT] = problem(ProblemDetails, DEFAULT_DESCRIPTION)
    return responses
