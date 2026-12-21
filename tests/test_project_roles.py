"""Project roles: HTTP contracts, the manage-roles permission, and system role protection."""

import asyncio
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import msgspec
import pytest

from app.features.projects.errors import ProjectRoleNameConflictError, ProjectRoleNotFoundError, SystemRoleProtectedError
from app.features.projects.schemas import CreateRoleRequest, RoleResponse, UpdateRoleRequest
from app.features.projects.services import roles as service
from app.models.orm import Permission, ProjectRole
from app.models.schema.types import ProjectId, ProjectRoleId, UserId
from tests.conftest import Transaction, session

ACTOR = UserId(UUID(int=101))
HEADERS = {"Authorization": f"Bearer {ACTOR}"}
ROLE = RoleResponse(
    id=ProjectRoleId(7),
    project_id=ProjectId(1),
    name="Analyst",
    description=None,
    is_system_role=False,
    permissions=["submission:view", "survey:view"],
    created_at=datetime.now(UTC),
)


@pytest.fixture
def role_service(monkeypatch, granted):
    granted.add("project:manage_roles")
    calls: list[tuple[Any, ...]] = []

    async def list_project_roles(session, project_id):
        calls.append(("list", project_id))
        return [ROLE]

    async def create_project_role(session, project_id, data):
        calls.append(("create", project_id, data))
        return ROLE

    async def update_project_role(session, project_id, role_id, data):
        calls.append(("update", project_id, role_id, data.model_dump(exclude_unset=True)))
        return ROLE

    async def delete_project_role(session, project_id, role_id):
        calls.append(("delete", project_id, role_id))

    for function in (list_project_roles, create_project_role, update_project_role, delete_project_role):
        monkeypatch.setattr(f"app.features.projects.services.roles.{function.__name__}", function)
    return calls


@pytest.fixture
def client(feature_client, role_service):
    return feature_client


def request(client, method, path="/projects/1/roles", body=None):
    return client.request(method, path, headers=HEADERS, json=body)


def test_role_routes_reach_the_service_with_typed_inputs(client, role_service):
    assert request(client, "GET").json() == [msgspec.to_builtins(ROLE)]
    created = request(client, "POST", body={"name": " Analyst ", "permissions": ["survey:view", "survey:view", "submission:view"]})
    assert created.status_code == 201
    updated = request(client, "PATCH", "/projects/1/roles/7", {"description": None, "permissions": []})
    assert updated.status_code == 200
    assert updated.headers["flowform-permission-token"]
    assert request(client, "DELETE", "/projects/1/roles/7").status_code == 204
    assert role_service == [
        ("list", 1),
        ("create", 1, CreateRoleRequest(name="Analyst", permissions=frozenset({"survey:view", "submission:view"}))),
        ("update", 1, 7, {"description": None, "permissions": frozenset()}),
        ("delete", 1, 7),
    ]


def test_role_operations_require_a_user_manage_roles_and_valid_input(client, role_service, granted):
    operations = [
        ("GET", "/projects/1/roles", None),
        ("POST", "/projects/1/roles", {"name": "Analyst"}),
        ("PATCH", "/projects/1/roles/7", {"name": "Analyst"}),
        ("DELETE", "/projects/1/roles/7", None),
    ]
    for method, path, body in operations:
        assert client.request(method, path, json=body).status_code == 401
        assert client.request(method, path, headers={"Authorization": "Bearer machine"}, json=body).status_code == 403
    for method, path, body in [
        ("POST", "/projects/1/roles", {"name": "Analyst", "permissions": ["survey:everything"]}),
        ("POST", "/projects/1/roles", {"name": ""}),
        ("POST", "/projects/1/roles", {"name": "Analyst", "is_system_role": True}),
        ("PATCH", "/projects/1/roles/7", {}),
        ("PATCH", "/projects/1/roles/7", {"name": None}),
        ("PATCH", "/projects/1/roles/7", {"permissions": None}),
        ("PATCH", "/projects/1/roles/7", {"is_system_role": False}),
        ("PATCH", "/projects/1/roles/0", {"name": "Analyst"}),
        ("DELETE", "/projects/1/roles/-1", None),
    ]:
        assert request(client, method, path, body).status_code == 400, (method, path, body)
    granted.discard("project:manage_roles")
    granted.add("project:edit")
    for method, path, body in operations:
        assert request(client, method, path, body).status_code == 403, (method, path)
    assert role_service == []


def test_role_failures_map_to_problem_responses(client, monkeypatch):
    for method, path, error, status in [
        ("POST", "/projects/1/roles", ProjectRoleNameConflictError, 409),
        ("PATCH", "/projects/1/roles/7", SystemRoleProtectedError, 422),
        ("PATCH", "/projects/1/roles/7", ProjectRoleNotFoundError, 404),
        ("DELETE", "/projects/1/roles/7", SystemRoleProtectedError, 422),
    ]:

        async def fail(*args, error=error):
            raise error

        operation = {"POST": "create_project_role", "PATCH": "update_project_role", "DELETE": "delete_project_role"}[method]
        monkeypatch.setattr(f"app.features.projects.services.roles.{operation}", fail)
        response = request(client, method, path, {"name": "Analyst"} if method != "DELETE" else None)
        assert (response.status_code, response.json()["detail"]) == (status, error.detail)


@pytest.fixture
def role_repository(monkeypatch):
    """The repository the role service uses, over one stored role."""
    state: dict[str, Any] = {"system": False, "exists": True, "permissions": {"survey:view"}, "calls": []}

    async def lock_project_role(session, project_id, role_id):
        state["calls"].append("lock")
        return state["system"] if state["exists"] else None

    async def update_project_role(session, project_id, role_id, data):
        state["calls"].append("update")

    async def clear_project_permissions(session, role_id):
        state["calls"].append("clear")
        state["permissions"] = set()

    async def assign_project_permissions(session, role_id, names):
        state["calls"].append("assign")
        state["permissions"] |= names

    async def is_system_role(session, project_id, role_id):
        state["calls"].append("read")
        return state["system"] if state["exists"] else None

    async def delete_project_role(session, project_id, role_id):
        state["calls"].append("delete")
        return state["exists"]

    async def read_project_role(session, project_id, role_id):
        role = ProjectRole(project_id=project_id, name="Analyst", is_system_role=state["system"])
        role.id, role.created_at = role_id, datetime.now(UTC)
        role.permissions = [Permission(name=name) for name in state["permissions"]]
        return role

    for function in (
        lock_project_role,
        is_system_role,
        update_project_role,
        clear_project_permissions,
        assign_project_permissions,
        delete_project_role,
        read_project_role,
    ):
        monkeypatch.setattr(f"app.features.projects.repositories.roles.{function.__name__}", function)
    return state


def update(transaction, data):
    return asyncio.run(service.update_project_role(session(transaction), ProjectId(1), ProjectRoleId(7), data))


def delete(transaction):
    return asyncio.run(service.delete_project_role(session(transaction), ProjectId(1), ProjectRoleId(7)))


def test_role_update_replaces_permissions_only_when_given(role_repository, transaction):
    updated = update(transaction, UpdateRoleRequest(permissions=frozenset({"survey:edit", "submission:view"})))
    assert updated.permissions == ["submission:view", "survey:edit"]
    assert role_repository["calls"] == ["lock", "update", "clear", "assign"]
    role_repository["calls"].clear()
    assert update(transaction, UpdateRoleRequest(name="Renamed")).permissions == ["submission:view", "survey:edit"]
    assert role_repository["calls"] == ["lock", "update"]
    assert transaction.outcome == "committed"


def test_system_roles_are_never_changed_or_deleted(role_repository):
    role_repository["system"] = True
    for operation, read in [(lambda t: update(t, UpdateRoleRequest(permissions=frozenset())), "lock"), (delete, "read")]:
        role_repository["calls"].clear()
        transaction = Transaction()
        with pytest.raises(SystemRoleProtectedError):
            operation(transaction)
        assert role_repository["calls"] == [read]
        assert transaction.outcome == "rolled back"


def test_a_role_outside_the_project_is_not_found(role_repository, transaction):
    role_repository["exists"] = False
    with pytest.raises(ProjectRoleNotFoundError):
        delete(transaction)
    assert role_repository["calls"] == ["read"]
