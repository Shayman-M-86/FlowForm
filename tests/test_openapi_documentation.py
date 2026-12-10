"""Every operation documents, derived from the route, its errors as the problem
details the API sends (invalid input where it takes input, an oversized body
where it takes a body, authentication where it authenticates, a refusal where a
guard can refuse, ``default`` for every other status) and its security: a
bearer token required, optional, or none, as the authentication middleware
decides."""

import re

import pytest
from litestar import Litestar, get
from litestar.handlers import HTTPRouteHandler
from litestar.openapi import ResponseSpec

from app.api.middleware.authentication import BEARER_SCHEME
from app.api.openapi import RouteDocumentation
from app.api.problems import MEDIA_TYPE, ProblemDetails
from app.core.app import create_app
from tests.settings_values import make_settings

app = create_app(make_settings())
SCHEMA = app.openapi_schema.to_schema()
METHODS = {"GET", "PUT", "POST", "PATCH", "DELETE"}


def operations():
    for route in app.routes:
        for handler in getattr(route, "route_handlers", []):
            if not isinstance(handler, HTTPRouteHandler) or not handler.include_in_schema:
                continue
            path = re.sub(r"\{(\w+):\w+\}", r"{\1}", route.path)
            if path not in SCHEMA["paths"]:  # the schema's own pages
                continue
            for method in handler.http_methods & METHODS:
                yield pytest.param(handler, SCHEMA["paths"][path][method.lower()], id=f"{method} {route.path}")


OPERATIONS = list(operations())


def test_every_documented_operation_is_checked():
    assert len(OPERATIONS) == sum(len({m.lower() for m in METHODS} & set(item)) for item in SCHEMA["paths"].values())


@pytest.mark.parametrize("handler,operation", OPERATIONS)
def test_errors_are_documented_as_problem_details(handler, operation):
    for status, response in operation["responses"].items():
        if status.startswith("2"):
            continue
        assert list(response["content"]) == [MEDIA_TYPE], status
        model = "ValidationProblem" if status == "400" else "ProblemDetails"
        assert response["content"][MEDIA_TYPE]["schema"] == {"$ref": f"#/components/schemas/{model}"}, status


@pytest.mark.parametrize("handler,operation", OPERATIONS)
def test_every_operation_documents_other_errors_by_default(handler, operation):
    assert "default" in operation["responses"]


@pytest.mark.parametrize("handler,operation", OPERATIONS)
def test_invalid_input_is_documented_where_there_is_input(handler, operation):
    takes_input = bool(operation.get("parameters") or operation.get("requestBody"))
    assert ("400" in operation["responses"]) == takes_input


@pytest.mark.parametrize("handler,operation", OPERATIONS)
def test_an_oversized_body_is_documented_where_there_is_a_body(handler, operation):
    assert ("413" in operation["responses"]) == ("requestBody" in operation)


@pytest.mark.parametrize("handler,operation", OPERATIONS)
def test_authentication_is_documented_where_it_is_required(handler, operation):
    assert ("401" in operation["responses"]) == (not handler.opt.get("exclude_from_auth"))


@pytest.mark.parametrize("handler,operation", OPERATIONS)
def test_a_guard_refusal_is_documented_where_there_is_a_guard(handler, operation):
    assert ("403" in operation["responses"]) == bool(handler.resolve_guards())


def test_the_bearer_scheme_is_declared():
    assert SCHEMA["components"]["securitySchemes"][BEARER_SCHEME] == {
        "type": "http",
        "scheme": "bearer",
        "bearerFormat": "JWT",
        "description": "An Auth0 access token.",
    }


@pytest.mark.parametrize("handler,operation", OPERATIONS)
def test_security_follows_the_authentication_middleware(handler, operation):
    if handler.opt.get("exclude_from_auth"):
        expected = None
    elif handler.opt.get("optional_auth"):
        expected = [{BEARER_SCHEME: []}, {}]
    else:
        expected = [{BEARER_SCHEME: []}]
    assert operation.get("security") == expected


@pytest.mark.parametrize("handler,operation", OPERATIONS)
def test_authentication_failure_is_documented_exactly_where_there_is_security(handler, operation):
    assert ("401" in operation["responses"]) == ("security" in operation)


def test_a_route_keeps_a_response_it_documents_itself():
    own = ResponseSpec(data_container=ProblemDetails, description="The thing is missing.", media_type=MEDIA_TYPE)

    @get("/thing", responses={404: own, 401: own}, opt={"exclude_from_auth": True})
    async def thing() -> None:
        return None

    responses = Litestar([thing], plugins=[RouteDocumentation()]).openapi_schema.to_schema()["paths"]["/thing"]["get"]["responses"]
    assert responses["404"]["description"] == responses["401"]["description"] == "The thing is missing."
    assert "default" in responses


def test_result_documents_the_canonical_snapshot_schema():
    snapshot = SCHEMA["components"]["schemas"]["SubmissionResponse"]["properties"]["snapshot"]
    assert snapshot == {"oneOf": [{"$ref": "#/components/schemas/SubmissionSnapshot"}, {"type": "null"}]}
