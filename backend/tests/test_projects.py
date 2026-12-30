"""HTTP contracts and user-only access, independent of database availability."""

import asyncio
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import msgspec
import pytest

from app.features.projects.errors import ProjectHasSubmissionsError, ProjectNotFoundError, ProjectSlugConflictError
from app.features.projects.schemas import ProjectPermissionsResponse, ProjectResponse, UpdateProjectRequest
from app.features.projects.services import projects as service
from app.models.schema.types import ProjectId, UserId
from tests.conftest import Transaction, connection

ACTOR = UserId(UUID(int=101))


@pytest.fixture
def project_service(monkeypatch, granted):
    calls: list[tuple[Any, ...]] = []
    project = ProjectResponse(id=ProjectId(1), name="Research", slug="research", created_by_user_id=ACTOR, created_at=datetime.now(UTC))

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
        return ProjectPermissionsResponse(permissions=["project:delete", "project:edit"])

    async def update(session, project_id, data):
        changes = data.model_dump(exclude_unset=True)
        calls.append(("update", project_id, changes))
        return msgspec.structs.replace(project, **changes)

    async def delete(session, project_id):
        calls.append(("delete", project_id))

    granted.update({"project:edit", "project:delete"})
    monkeypatch.setattr("app.features.projects.services.projects.update_project", update)
    monkeypatch.setattr("app.features.projects.services.projects.delete_project", delete)
    monkeypatch.setattr("app.features.projects.services.projects.create_project", create)
    monkeypatch.setattr("app.features.projects.services.projects.list_projects", list_projects)
    monkeypatch.setattr("app.features.projects.services.projects.get_project", get_project)
    monkeypatch.setattr("app.features.projects.services.projects.get_my_permissions", get_permissions)
    return calls, granted


@pytest.fixture
def project_client(feature_client, project_service):
    calls, granted = project_service
    return feature_client, calls, granted


HEADERS = {"Authorization": f"Bearer {ACTOR}"}


def test_project_routes_receive_typed_identity_and_inputs(project_client):
    client, calls, _ = project_client
    created = client.post("/api/v1/projects", headers=HEADERS, json={"name": " Research ", "slug": "research"})
    assert created.status_code == 201
    assert created.json()["created_by_user_id"] == str(ACTOR)
    assert client.get("/api/v1/projects", headers=HEADERS).json() == [created.json()]
    assert client.get("/api/v1/projects/1", headers=HEADERS).json() == created.json()
    permissions = client.get("/api/v1/projects/1/my-permissions", headers=HEADERS)
    assert permissions.json() == {"permissions": ["project:delete", "project:edit"]}
    updated = client.patch("/api/v1/projects/1", headers=HEADERS, json={"slug": "renamed"})
    assert updated.status_code == 200 and updated.json()["slug"] == "renamed"
    assert updated.headers["flowform-permission-token"]
    assert client.delete("/api/v1/projects/1", headers=HEADERS).status_code == 204
    assert calls == [
        ("create", "Research", "research", ACTOR),
        ("list", ACTOR),
        ("get", 1, ACTOR),
        ("permissions", 1, ACTOR),
        ("update", 1, {"slug": "renamed"}),
        ("delete", 1),
    ]


def test_projects_require_a_user_valid_input_and_permission_before_any_work(project_client):
    client, calls, granted = project_client
    for method, path in [
        ("POST", "/api/v1/projects"),
        ("GET", "/api/v1/projects"),
        ("GET", "/api/v1/projects/1"),
        ("GET", "/api/v1/projects/1/my-permissions"),
        ("PATCH", "/api/v1/projects/1"),
        ("DELETE", "/api/v1/projects/1"),
    ]:
        body = {"name": "Test", "slug": "test"} if method in {"POST", "PATCH"} else None
        for authorization, status in [(None, 401), ("Bearer invalid", 401), ("Bearer machine", 403)]:
            response = client.request(method, path, headers={"Authorization": authorization} if authorization else {}, json=body)
            assert response.status_code == status, (method, path, authorization)
            assert response.headers["content-type"] == "application/problem+json"
    invalid = [
        ("POST", "/api/v1/projects", {"name": "", "slug": "test"}),
        ("POST", "/api/v1/projects", {"name": "Test", "slug": "Invalid Slug"}),
        ("POST", "/api/v1/projects", {"name": "Test", "slug": "test", "owner": "someone"}),
        *[
            ("GET", path, None)
            for path in ["/api/v1/projects/0", "/api/v1/projects/-1", "/api/v1/projects/0/my-permissions", "/api/v1/projects/-1/my-permissions"]
        ],
        *[
            ("PATCH", "/api/v1/projects/1", body)
            for body in [
                {},
                {"name": None},
                {"slug": None},
                {"name": None, "slug": "renamed"},
                {"slug": "Invalid Slug"},
                {"name": ""},
                {"created_by_user_id": str(ACTOR)},
            ]
        ],
    ]
    for method, path, body in invalid:
        assert client.request(method, path, headers=HEADERS, json=body).status_code == 400, (method, path, body)
    for method, missing in [("PATCH", "project:edit"), ("DELETE", "project:delete")]:
        granted.discard(missing)
        response = client.request(method, "/api/v1/projects/1", headers=HEADERS, json={"name": "Renamed"} if method == "PATCH" else None)
        assert response.status_code == 403
        assert "flowform-permission-token" not in response.headers
    assert calls == []


def test_project_mutation_failures_map_to_problem_responses(project_client, monkeypatch):
    client, _, _ = project_client
    for method, error, status in [
        ("PATCH", ProjectSlugConflictError, 409),
        ("PATCH", ProjectNotFoundError, 404),
        ("DELETE", ProjectHasSubmissionsError, 409),
        ("DELETE", ProjectNotFoundError, 404),
    ]:

        async def fail(*args, error=error):
            raise error

        monkeypatch.setattr(f"app.features.projects.services.projects.{'update' if method == 'PATCH' else 'delete'}_project", fail)
        response = client.request(method, "/api/v1/projects/1", headers=HEADERS, json={"name": "Renamed"} if method == "PATCH" else None)
        assert (response.status_code, response.json()["detail"]) == (status, error.detail)


@pytest.fixture
def project_repository(monkeypatch):
    """The repository functions deletion and updates use, recording their calls."""
    state: dict[str, Any] = {"exists": True, "submissions": False, "calls": []}

    async def delete_project(session, project_id):
        state["calls"].append("delete")
        if state["submissions"]:
            raise ProjectHasSubmissionsError
        return state["exists"]

    async def update_project(session, project_id, data):
        state["calls"].append("update")
        if not state["exists"]:
            return None
        return ProjectResponse(
            id=project_id,
            created_by_user_id=ACTOR,
            created_at=datetime.now(UTC),
            **{"name": "Research", "slug": "research", **data.model_dump(exclude_none=True)},
        )

    for function in (delete_project, update_project):
        monkeypatch.setattr(f"app.features.projects.repositories.projects.{function.__name__}", function)
    return state


def test_a_project_is_deleted_unless_it_has_submissions(project_repository):
    transaction = Transaction()
    asyncio.run(service.delete_project(connection(transaction), ProjectId(1)))
    assert project_repository["calls"] == ["delete"] and transaction.outcome == "committed"

    project_repository["submissions"], transaction = True, Transaction()
    with pytest.raises(ProjectHasSubmissionsError):
        asyncio.run(service.delete_project(connection(transaction), ProjectId(1)))
    assert transaction.outcome == "rolled back"


def test_project_update_changes_only_the_supplied_fields(project_repository, transaction):
    updated = asyncio.run(service.update_project(connection(transaction), ProjectId(1), UpdateProjectRequest(name="Renamed")))
    assert (updated.name, updated.slug) == ("Renamed", "research")
    assert transaction.outcome == "committed"


def test_missing_project_is_neither_deleted_nor_updated(project_repository, transaction):
    project_repository["exists"] = False
    with pytest.raises(ProjectNotFoundError):
        asyncio.run(service.delete_project(connection(transaction), ProjectId(1)))
    with pytest.raises(ProjectNotFoundError):
        asyncio.run(service.update_project(connection(transaction), ProjectId(1), UpdateProjectRequest(name="Renamed")))
    assert project_repository["calls"] == ["delete", "update"]
