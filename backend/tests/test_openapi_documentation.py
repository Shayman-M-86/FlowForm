"""Every operation documents, derived from the route, its errors as the problem
details the API sends (invalid input where it takes input, an oversized body
where it takes a body, authentication where it authenticates, a refusal where a
guard can refuse, ``default`` for every other status) and its security: a
bearer token required, optional, or none, as the authentication middleware
decides."""

import re

from litestar import Litestar, get
from litestar.handlers import HTTPRouteHandler
from litestar.openapi import ResponseSpec

from app.api.middleware.authentication import BEARER_SCHEME
from app.api.openapi import RouteDocumentation
from app.api.problems import MEDIA_TYPE, ProblemDetails
from app.core.app import create_app
from tests.settings_values import make_settings

APP = create_app(make_settings())
SCHEMA = APP.openapi_schema.to_schema()
METHODS = {"GET", "PUT", "POST", "PATCH", "DELETE"}


def operations():
    for route in APP.routes:
        for handler in getattr(route, "route_handlers", []):
            if not isinstance(handler, HTTPRouteHandler) or not handler.include_in_schema:
                continue
            path = re.sub(r"\{(\w+):\w+\}", r"{\1}", route.path)
            if path not in SCHEMA["paths"]:  # the schema's own pages
                continue
            for method in handler.http_methods & METHODS:
                yield f"{method} {route.path}", handler, SCHEMA["paths"][path][method.lower()]


def problems(handler: HTTPRouteHandler, operation: dict) -> list[str]:
    responses = operation["responses"]
    found = []
    for status, response in responses.items():
        if status.startswith("2"):
            continue
        model = "ValidationProblem" if status == "400" else "ProblemDetails"
        if response.get("content") != {MEDIA_TYPE: {"schema": {"$ref": f"#/components/schemas/{model}"}}}:
            found.append(f"{status} is not documented as {model}")
    if handler.opt.get("exclude_from_auth"):
        security = None
    elif handler.opt.get("optional_auth"):
        security = [{BEARER_SCHEME: []}, {}]
    else:
        security = [{BEARER_SCHEME: []}]
    expected = {
        "default": True,
        "400": bool(operation.get("parameters") or operation.get("requestBody")),
        "413": "requestBody" in operation,
        "401": not handler.opt.get("exclude_from_auth"),
        "403": bool(handler.resolve_guards()),
    }
    found += [f"{status} documented: {status in responses}" for status, wanted in expected.items() if (status in responses) != wanted]
    if operation.get("security") != security:
        found.append(f"security {operation.get('security')} != {security}")
    return found


def test_every_operation_documents_its_errors_and_security():
    checked = list(operations())
    documented = sum(len({m.lower() for m in METHODS} & set(item)) for item in SCHEMA["paths"].values())
    assert len(checked) == documented
    failures = {name: found for name, handler, operation in checked if (found := problems(handler, operation))}
    assert failures == {}


def test_shared_components():
    assert SCHEMA["components"]["securitySchemes"][BEARER_SCHEME] == {
        "type": "http",
        "scheme": "bearer",
        "bearerFormat": "JWT",
        "description": "An Auth0 access token.",
    }
    snapshot = SCHEMA["components"]["schemas"]["SubmissionResponse"]["properties"]["snapshot"]
    assert snapshot == {"oneOf": [{"$ref": "#/components/schemas/SubmissionSnapshot"}, {"type": "null"}]}


def test_dependencies_are_not_parameters_and_path_ids_are_positive():
    paths = SCHEMA["paths"]
    assert "parameters" not in paths["/api/v1/projects"]["get"]
    assert "parameters" not in paths["/api/v1/projects"]["post"]
    assert paths["/api/v1/projects"]["post"]["tags"] == ["Projects"]
    parameters = paths["/api/v1/projects/{project_id}/roles/{role_id}"]["patch"]["parameters"]
    assert {parameter["name"]: (parameter["in"], parameter["schema"]["exclusiveMinimum"]) for parameter in parameters} == {
        "project_id": ("path", 0),
        "role_id": ("path", 0),
    }


def test_a_route_keeps_a_response_it_documents_itself():
    own = ResponseSpec(data_container=ProblemDetails, description="The thing is missing.", media_type=MEDIA_TYPE)

    @get("/thing", responses={404: own, 401: own}, opt={"exclude_from_auth": True})
    async def thing() -> None:
        return None

    responses = Litestar([thing], plugins=[RouteDocumentation()]).openapi_schema.to_schema()["paths"]["/thing"]["get"]["responses"]
    assert responses["404"]["description"] == responses["401"]["description"] == "The thing is missing."
    assert "default" in responses
