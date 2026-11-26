"""Mounted routes must not translate input guards into generic server errors."""

from textwrap import dedent, indent

import pytest

pytest.importorskip("flowcheck")

from flowcheck import git  # noqa: E402
from flowcheck.cli import report  # noqa: E402
from flowcheck.project import Project  # noqa: E402
from flowcheck.rules import analyse  # noqa: E402
from test_flowcheck import app_copy as app_copy  # noqa: E402

ROUTES = "app/features/surveys/routes.py"
RULE = "FF-R3-005"


def route(
    root,
    body,
    parameters="project_id: PathDatabaseId, survey_id: PathDatabaseId",
    extra="",
):
    source = dedent("""
        from litestar import Router, Request, get
        from litestar.params import FromPath, FromQuery, FromHeader, FromCookie
        from litestar.exceptions import ValidationException, NotFoundException
        from app.models.schema.types import PathDatabaseId
        from app.features.surveys.schemas import SurveyRead
        from app.features.health.errors import DatabaseUnavailableError
    """)
    source += dedent(extra) + "\n"
    source += '@get("/{survey_id:int}")\n'
    source += f"async def example({parameters}) -> dict:\n"
    source += indent(dedent(body).strip() + "\n", "    ")
    source += '\nrouter = Router("/projects/{project_id:int}/surveys", route_handlers=[example])\n'
    (root / ROUTES).write_text(source)


def findings(root):
    return [d for d in analyse(Project(root)) if d.rule == RULE]


def test_actual_route_guard_is_an_error_at_raise_statement(app_copy):
    found = findings(app_copy)
    assert len(found) == 1
    item = found[0]
    assert item.path == ROUTES and item.severity == "error"
    assert item.confidence == "confirmed"
    assert "ValueError" in item.message and "HTTP 500" in item.message
    assert "project_id, survey_id" in "\n".join(item.evidence)
    assert "not project_id or not survey_id" in "\n".join(item.evidence)
    assert (
        "raise ValueError"
        in (app_copy / ROUTES).read_text().splitlines()[item.line - 1]
    )
    assert item.column == 9


@pytest.mark.parametrize(
    "exception",
    ["ValueError", "TypeError", "RuntimeError", "AssertionError", "Exception"],
)
def test_generic_exception_under_request_input_guard(app_copy, exception):
    route(
        app_copy,
        f"if not project_id or not survey_id:\n    raise {exception}('invalid input')\nreturn {{}}",
    )
    assert len(findings(app_copy)) == 1


@pytest.mark.parametrize(
    "body,parameters",
    [
        (
            "if not limit:\n    raise ValueError('missing limit')\nreturn {}",
            "limit: FromQuery[int]",
        ),
        (
            "if not token:\n    raise ValueError('missing token')\nreturn {}",
            "token: FromHeader[str]",
        ),
        (
            "if not session:\n    raise ValueError('missing session')\nreturn {}",
            "session: FromCookie[str]",
        ),
        (
            "if not data.id:\n    raise ValueError('missing id')\nreturn {}",
            "data: SurveyRead",
        ),
        (
            "if not request.path_params.get('project_id'):\n    raise ValueError('missing id')\nreturn {}",
            "request: Request",
        ),
        (
            "if not request.query_params.get('limit'):\n    raise ValueError('missing limit')\nreturn {}",
            "request: Request",
        ),
        (
            "invalid = not project_id\nif invalid:\n    raise ValueError('invalid input')\nreturn {}",
            "project_id: PathDatabaseId",
        ),
        (
            "value = project_id\nif value is None:\n    raise ValueError('invalid input')\nreturn {}",
            "project_id: PathDatabaseId",
        ),
    ],
)
def test_request_sources_and_local_aliases(app_copy, body, parameters):
    route(app_copy, body, parameters)
    assert len(findings(app_copy)) == 1


@pytest.mark.parametrize(
    "body,extra",
    [
        (
            "if not project_id:\n    raise InvalidInput('invalid input')\nreturn {}",
            "from builtins import ValueError as InvalidInput",
        ),
        (
            "error = ValueError('invalid input')\nif not project_id:\n    raise error\nreturn {}",
            "",
        ),
        (
            "if project_id:\n    return {}\nelse:\n    raise ValueError('invalid input')",
            "",
        ),
    ],
)
def test_exception_aliases_and_else_guards(app_copy, body, extra):
    route(app_copy, body, extra=extra)
    assert len(findings(app_copy)) == 1


@pytest.mark.parametrize(
    "exception",
    ["ValidationException", "NotFoundException", "DatabaseUnavailableError"],
)
def test_framework_and_application_errors_are_not_banned(app_copy, exception):
    route(
        app_copy,
        f"if not project_id:\n    raise {exception}('expected failure')\nreturn {{}}",
    )
    assert findings(app_copy) == []


@pytest.mark.parametrize(
    "body,extra",
    [
        ("raise ValueError('unexpected implementation error')", ""),
        (
            "if not INITIALIZED:\n    raise RuntimeError('not initialized')\nreturn {}",
            "INITIALIZED = False",
        ),
        (
            "if project_id:\n    if not INITIALIZED:\n        raise RuntimeError('not initialized')\nreturn {}",
            "INITIALIZED = False",
        ),
        (
            "project_id = None\nif not project_id:\n    raise RuntimeError('internal state')\nreturn {}",
            "",
        ),
        (
            "def helper():\n    if not project_id:\n        raise ValueError('nested helper')\nreturn {}",
            "",
        ),
        (
            "if not project_id:\n    raise ValueError('application-defined error')\nreturn {}",
            "from app.core.errors import ApplicationError\nclass ValueError(ApplicationError):\n    pass",
        ),
    ],
)
def test_unexpected_failures_and_unrelated_scopes_are_not_request_validation(
    app_copy, body, extra
):
    route(app_copy, body, extra=extra)
    assert findings(app_copy) == []


def test_service_and_unmounted_handler_remain_outside_route_scope(app_copy):
    route(
        app_copy,
        "return {}",
        extra="""
        @get('/unmounted/{value:int}')
        async def unmounted(value: FromPath[int]) -> dict:
            if not value:
                raise ValueError('invalid input')
            return {}
    """,
    )
    service = app_copy / "app/features/surveys/service.py"
    service.write_text(
        service.read_text()
        + "\ndef helper(value):\n    if not value:\n        raise ValueError('service validation')\n"
    )
    assert findings(app_copy) == []


def test_git_reports_introduced_and_resolved_manual_validation(app_copy):
    route(app_copy, "return {}")
    git.git(app_copy, "add", "app")
    git.git(
        app_copy,
        "-c",
        "user.name=Flowcheck Tests",
        "-c",
        "user.email=flowcheck@example.test",
        "commit",
        "-qm",
        "native validation",
    )
    route(
        app_copy, "if not project_id:\n    raise ValueError('invalid input')\nreturn {}"
    )
    result, code = report(app_copy, "diff", "HEAD", [])
    introduced = [d for d in result["diagnostics"]["introduced"] if d["rule"] == RULE]
    assert code == 1 and len(introduced) == 1
    assert introduced[0]["path"] == ROUTES and introduced[0]["evidence"]
    git.git(app_copy, "add", "app")
    git.git(
        app_copy,
        "-c",
        "user.name=Flowcheck Tests",
        "-c",
        "user.email=flowcheck@example.test",
        "commit",
        "-qm",
        "manual validation",
    )
    route(app_copy, "return {}")
    result, _ = report(app_copy, "diff", "HEAD", [])
    assert len([d for d in result["diagnostics"]["resolved"] if d["rule"] == RULE]) == 1
    assert not [d for d in result["diagnostics"]["introduced"] if d["rule"] == RULE]


def test_rule_supports_project_policy(app_copy):
    (app_copy / "pyproject.toml").write_text(f'[tool.flowcheck]\nwarn = ["{RULE}"]\n')
    result, _ = report(app_copy, "check", "HEAD", [])
    found = [d for d in result["diagnostics"] if d["rule"] == RULE]
    assert len(found) == 1 and found[0]["severity"] == "warning"
