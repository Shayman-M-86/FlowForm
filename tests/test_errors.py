"""One error convention: categories in app/core/errors.py, responses in app/api/errors.py."""

import logging

import pytest
from litestar import Router, get
from litestar.testing import TestClient

from app.api.problems import ValidationProblem
from app.core.app import create_app
from app.core.errors import (
    ApplicationError,
    ConflictError,
    NotFoundError,
    RejectedError,
    UnavailableError,
)
from tests.settings_values import make_settings


class SurveyNotFoundError(NotFoundError):
    detail = "The survey does not exist."


def raising(error: Exception):
    # Public probe routes: the authentication middleware skips them.
    @get(f"/{type(error).__name__}", sync_to_thread=False, exclude_from_auth=True)
    def handler() -> None:
        raise error

    return handler


ERRORS = [
    SurveyNotFoundError("survey 7 is missing from table surveys"),
    ConflictError("duplicate slug"),
    RejectedError("survey is archived"),
    UnavailableError("database timed out"),
    ApplicationError("unexpected state"),
    ValueError("secret internals"),
]


@pytest.fixture
def client(tmp_path):
    app = create_app(make_settings(f"sqlite+aiosqlite:///{tmp_path / 'core.db'}", f"sqlite+aiosqlite:///{tmp_path / 'response.db'}"))
    app.register(Router("/probe", route_handlers=[raising(e) for e in ERRORS]))
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


@pytest.mark.parametrize(
    ("name", "status", "title", "detail"),
    [
        ("SurveyNotFoundError", 404, "Not Found", "The survey does not exist."),
        ("ConflictError", 409, "Conflict", ConflictError.detail),
        ("RejectedError", 422, "Unprocessable Content", RejectedError.detail),
        ("UnavailableError", 503, "Service Unavailable", UnavailableError.detail),
        ("ApplicationError", 500, "Internal Server Error", ApplicationError.detail),
        ("ValueError", 500, "Internal Server Error", "An unexpected error occurred."),
    ],
)
def test_every_error_is_problem_details_by_category(client, name, status, title, detail):
    response = client.get(f"/probe/{name}")
    assert response.status_code == status
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json() == {"status": status, "title": title, "detail": detail}
    # The exception's own message is for logs only.
    assert "secret" not in response.text and "table" not in response.text


def test_framework_errors_share_the_format(client):
    for path, status in (("/nowhere", 404), ("/projects/1/surveys/1", 401)):
        response = client.get(path)
        assert response.status_code == status
        assert response.headers["content-type"] == "application/problem+json"


def test_a_framework_error_titles_its_status_and_details_the_occurrence(client):
    response = client.post("/respondent/links/resolve", json={"unexpected": 1})
    body = response.json()
    assert response.status_code == 400
    assert body["title"] == "Bad Request"
    assert body["detail"] == "Validation failed for POST /respondent/links/resolve"
    assert {"message": "Extra inputs are not permitted", "key": "unexpected", "source": "body"} in body["extra"]


def test_only_failures_are_logged(client, caplog):
    with caplog.at_level(logging.INFO):
        for name in ("SurveyNotFoundError", "ConflictError", "RejectedError"):
            client.get(f"/probe/{name}")
        client.get("/nowhere")
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]

    caplog.clear()
    with caplog.at_level(logging.INFO):
        client.get("/probe/UnavailableError")
    [warning] = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert warning.levelno == logging.WARNING and "Traceback" not in warning.getMessage()

    caplog.clear()
    with caplog.at_level(logging.INFO):
        client.get("/probe/ValueError")
    [error] = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert error.levelno == logging.ERROR
    assert error.getMessage().startswith("Uncaught exception")
    # The exception is attached, so log exporters record its type and stack.
    assert error.exc_info and str(error.exc_info[1]) == "secret internals"


SNAPSHOT = "/respondent/submission-sessions/current/snapshot"
USER = {"Authorization": "Bearer 00000000-0000-0000-0000-000000000001"}


@pytest.mark.parametrize(
    ("method", "path", "body", "failures"),
    [
        ("GET", "/projects/1/surveys/1/submissions?page=abc", None, [("page", "query")]),
        ("GET", "/projects/1/surveys/0/submissions", None, [("survey_id", "path")]),
        ("POST", "/projects", b'{"name": "Project", "slug": 5}', [("slug", "body")]),
        ("POST", "/projects", b"[1]", [(None, "body")]),
        ("POST", "/projects", b"", [(None, "body")]),
        ("POST", "/projects", b"{bad", [(None, "body")]),
        (
            "PUT",
            SNAPSHOT,
            b'{"submission_token": "t", "revision": "1", "answers": [{"state": "answered", "field_uuid": "x", "value": 1}]}',
            # msgspec stops at the first error, which Litestar reports without a path.
            [(None, "body")],
        ),
    ],
    ids=["query", "path", "body field", "body not an object", "no body", "malformed body", "msgspec body"],
)
def test_invalid_input_is_one_shape_wherever_it_fails(feature_client, granted, method, path, body, failures):
    # Granted, so the permission guard passes and validation decides.
    granted.update({"submission:view"})
    response = feature_client.request(method, path, content=body, headers={**USER, "Content-Type": "application/json"})
    assert response.status_code == 400
    assert response.headers["content-type"] == "application/problem+json"
    problem = response.json()
    assert set(problem) == set(ValidationProblem.model_fields)
    ValidationProblem.model_validate(problem)
    # Each failure names its source, and a body key is a path into the body (no union member).
    assert [(field.get("key"), field.get("source")) for field in problem["extra"]] == failures
    assert all(field["message"] for field in problem["extra"])


def test_a_missing_body_is_explained(feature_client):
    response = feature_client.post("/projects", headers=USER)
    assert response.json()["extra"] == [{"message": "A request body is required.", "source": "body"}]
