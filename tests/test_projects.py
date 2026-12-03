"""HTTP contracts and user-only access, independent of database availability."""

import asyncio
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from litestar.testing import TestClient

from app.api.guards.permissions.tokens import Grant
from app.core.app import create_app
from app.core.settings import Settings
from app.features.projects import service
from app.features.projects.errors import ProjectHasSubmissionsError, ProjectNotFoundError, ProjectSlugConflictError
from app.features.projects.schemas import ProjectPermissions, ProjectRead, UpdateProjectRequest
from app.models.schema.enums import PermissionName
from app.models.schema.types import ProjectId, UserId

ACTOR = UserId(UUID(int=101))


@pytest.fixture
def project_client(monkeypatch, mock_user_auth, health_settings):
    values: dict[str, Any] = {
        **health_settings,
        "_env_file": None,
        "core_database_url": "sqlite+aiosqlite:///:memory:",
        "response_database_url": "sqlite+aiosqlite:///:memory:",
    }
    calls: list[tuple[Any, ...]] = []
    project = ProjectRead(id=ProjectId(1), name="Research", slug="research", created_by_user_id=ACTOR, created_at=datetime.now(UTC))

    async def create(session, user_id, data):
        calls.append(("create", data.name, data.slug, user_id))
        return project

    async def list_projects(session, user_id):
        calls.append(("list", user_id))
        return [project]

    async def get_project(session, user_id, project_id):
        calls.append(("get", project_id, user_id))
        return project

    async def get_permissions(session, user_id, project_id):
        calls.append(("permissions", project_id, user_id))
        return ProjectPermissions(permissions=["project:delete", "project:edit"])

    async def update(session, project_id, data):
        changes = data.model_dump(exclude_none=True)
        calls.append(("update", project_id, changes))
        return project.model_copy(update=changes)

    async def delete(session, project_id):
        calls.append(("delete", project_id))

    granted: set[PermissionName] = {"project:edit", "project:delete"}

    async def get_grant(session, user_id, project_id, survey_id):
        return Grant(user_id=user_id, project_id=project_id, survey_id=survey_id, permissions=frozenset(granted))

    monkeypatch.setattr("app.api.guards.permissions.repository.get_grant", get_grant)
    monkeypatch.setattr("app.features.projects.service.update_project", update)
    monkeypatch.setattr("app.features.projects.service.delete_project", delete)
    monkeypatch.setattr("app.features.projects.service.create_project", create)
    monkeypatch.setattr("app.features.projects.service.list_projects", list_projects)
    monkeypatch.setattr("app.features.projects.service.get_project", get_project)
    monkeypatch.setattr("app.features.projects.service.get_my_permissions", get_permissions)
    with TestClient(create_app(Settings(**values))) as client:
        yield client, calls, granted


def test_project_routes_receive_typed_identity_and_inputs(project_client):
    client, calls, _ = project_client
    headers = {"Authorization": f"Bearer {ACTOR}"}
    created = client.post("/projects", headers=headers, json={"name": " Research ", "slug": "research"})
    assert created.status_code == 201
    assert created.json()["created_by_user_id"] == str(ACTOR)
    assert client.get("/projects", headers=headers).json() == [created.json()]
    assert client.get("/projects/1", headers=headers).json() == created.json()
    permissions = client.get("/projects/1/my-permissions", headers=headers)
    assert permissions.json() == {"permissions": ["project:delete", "project:edit"]}
    assert calls == [("create", "Research", "research", ACTOR), ("list", ACTOR), ("get", 1, ACTOR), ("permissions", 1, ACTOR)]


@pytest.mark.parametrize("authorization,status", [(None, 401), ("Bearer invalid", 401), ("Bearer machine", 403)])
@pytest.mark.parametrize(
    "method,path",
    [
        ("POST", "/projects"),
        ("GET", "/projects"),
        ("GET", "/projects/1"),
        ("GET", "/projects/1/my-permissions"),
        ("PATCH", "/projects/1"),
        ("DELETE", "/projects/1"),
    ],
)
def test_projects_require_a_user_before_any_work(project_client, authorization, status, method, path):
    client, calls, _ = project_client
    headers = {"Authorization": authorization} if authorization else {}
    response = client.request(method, path, headers=headers, json={"name": "Test", "slug": "test"} if method in {"POST", "PATCH"} else None)
    assert response.status_code == status
    assert response.headers["content-type"] == "application/problem+json"
    assert calls == []


@pytest.mark.parametrize(
    "body", [{"name": "", "slug": "test"}, {"name": "Test", "slug": "Invalid Slug"}, {"name": "Test", "slug": "test", "owner": "someone"}]
)
def test_project_creation_validates_the_boundary(project_client, body):
    client, calls, _ = project_client
    assert client.post("/projects", headers={"Authorization": f"Bearer {ACTOR}"}, json=body).status_code == 400
    assert calls == []


@pytest.mark.parametrize("path", ["/projects/0", "/projects/-1", "/projects/0/my-permissions", "/projects/-1/my-permissions"])
def test_project_ids_must_be_positive(project_client, path):
    client, calls, _ = project_client
    assert client.get(path, headers={"Authorization": f"Bearer {ACTOR}"}).status_code == 400
    assert calls == []


def test_project_openapi_has_no_dependency_query_parameters(project_client):
    client, _, _ = project_client
    paths = client.get("/schema/openapi.json").json()["paths"]
    assert "parameters" not in paths["/projects"]["get"]
    assert "parameters" not in paths["/projects"]["post"]
    assert paths["/projects"]["post"]["tags"] == ["Projects"]
    parameter = paths["/projects/{project_id}"]["get"]["parameters"][0]
    assert parameter["in"] == "path"
    assert parameter["schema"]["exclusiveMinimum"] == 0


def test_project_updates_and_deletion_reach_the_service_once_permitted(project_client):
    client, calls, _ = project_client
    headers = {"Authorization": f"Bearer {ACTOR}"}
    updated = client.patch("/projects/1", headers=headers, json={"name": None, "slug": "renamed"})
    assert updated.status_code == 200
    assert updated.json()["slug"] == "renamed"
    assert updated.headers["flowform-permission-token"]
    assert client.delete("/projects/1", headers=headers).status_code == 204
    assert calls == [("update", 1, {"slug": "renamed"}), ("delete", 1)]


@pytest.mark.parametrize("method,missing", [("PATCH", "project:edit"), ("DELETE", "project:delete")])
def test_project_updates_and_deletion_require_their_permission(project_client, method, missing):
    client, calls, granted = project_client
    granted.discard(missing)
    response = client.request(
        method, "/projects/1", headers={"Authorization": f"Bearer {ACTOR}"}, json={"name": "Renamed"} if method == "PATCH" else None
    )
    assert response.status_code == 403
    assert "flowform-permission-token" not in response.headers
    assert calls == []


@pytest.mark.parametrize("body", [{}, {"name": None}, {"slug": None}, {"slug": "Invalid Slug"}, {"name": ""}, {"created_by_user_id": str(ACTOR)}])
def test_project_update_validates_the_boundary(project_client, body):
    client, calls, _ = project_client
    assert client.patch("/projects/1", headers={"Authorization": f"Bearer {ACTOR}"}, json=body).status_code == 400
    assert calls == []


@pytest.mark.parametrize(
    "method,error,status",
    [
        ("PATCH", ProjectSlugConflictError, 409),
        ("PATCH", ProjectNotFoundError, 404),
        ("DELETE", ProjectHasSubmissionsError, 409),
        ("DELETE", ProjectNotFoundError, 404),
    ],
)
def test_project_mutation_failures_map_to_problem_responses(project_client, monkeypatch, method, error, status):
    client, _, _ = project_client

    async def fail(*args):
        raise error

    monkeypatch.setattr(f"app.features.projects.service.{'update' if method == 'PATCH' else 'delete'}_project", fail)
    response = client.request(
        method, "/projects/1", headers={"Authorization": f"Bearer {ACTOR}"}, json={"name": "Renamed"} if method == "PATCH" else None
    )
    assert response.status_code == status
    assert response.json()["detail"] == error.detail


class Transaction:
    """A session whose transaction records whether it committed."""

    def __init__(self) -> None:
        self.outcome: str | None = None

    def begin(self):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, error_type, error, traceback):
        self.outcome = "rolled back" if error else "committed"


@pytest.fixture
def project_repository(monkeypatch):
    """The repository functions deletion and updates use, recording their calls."""
    state: dict[str, Any] = {"exists": True, "submissions": False, "calls": []}

    async def lock_project(session, project_id):
        state["calls"].append("lock")
        return project_id if state["exists"] else None

    async def has_submission_sessions(session, project_id):
        state["calls"].append("submissions")
        return state["submissions"]

    async def delete_project(session, project_id):
        state["calls"].append("delete")

    async def update_project(session, project_id, data):
        state["calls"].append("update")
        if not state["exists"]:
            return None
        return ProjectRead(
            id=project_id,
            created_by_user_id=ACTOR,
            created_at=datetime.now(UTC),
            **{"name": "Research", "slug": "research", **data.model_dump(exclude_none=True)},
        )

    for function in (lock_project, has_submission_sessions, delete_project, update_project):
        monkeypatch.setattr(f"app.features.projects.repository.{function.__name__}", function)
    return state


def test_project_deletion_locks_checks_submissions_then_deletes(project_repository):
    session = Transaction()
    asyncio.run(service.delete_project(session, ProjectId(1)))  # type: ignore[arg-type]
    assert project_repository["calls"] == ["lock", "submissions", "delete"]
    assert session.outcome == "committed"


def test_project_with_submissions_is_not_deleted(project_repository):
    project_repository["submissions"] = True
    session = Transaction()
    with pytest.raises(ProjectHasSubmissionsError):
        asyncio.run(service.delete_project(session, ProjectId(1)))  # type: ignore[arg-type]
    assert project_repository["calls"] == ["lock", "submissions"]
    assert session.outcome == "rolled back"


def test_missing_project_is_neither_deleted_nor_updated(project_repository):
    project_repository["exists"] = False
    with pytest.raises(ProjectNotFoundError):
        asyncio.run(service.delete_project(Transaction(), ProjectId(1)))  # type: ignore[arg-type]
    with pytest.raises(ProjectNotFoundError):
        asyncio.run(service.update_project(Transaction(), ProjectId(1), UpdateProjectRequest(name="Renamed")))  # type: ignore[arg-type]
    assert project_repository["calls"] == ["lock", "update"]


def test_project_update_changes_only_the_supplied_fields(project_repository):
    session = Transaction()
    updated = asyncio.run(service.update_project(session, ProjectId(1), UpdateProjectRequest(name="Renamed")))  # type: ignore[arg-type]
    assert (updated.name, updated.slug) == ("Renamed", "research")
    assert session.outcome == "committed"
