"""Project members: HTTP contracts, the manage-members permission, and the
self-action and owner protections."""

import asyncio
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import msgspec
import pytest

from app.features.projects.errors import MemberNotFoundError, MemberSelfActionError, OwnerProtectedError, ProjectRoleNotFoundError
from app.features.projects.schemas import MemberResponse, UpdateMemberRequest
from app.features.projects.services import members as service
from app.models.schema.types import MembershipId, ProjectId, ProjectRoleId, UserId

ACTOR = UserId(UUID(int=101))
OTHER = UserId(UUID(int=202))
HEADERS = {"Authorization": f"Bearer {ACTOR}"}


def member(user_id=OTHER, is_owner=False) -> MemberResponse:
    return MemberResponse(
        id=MembershipId(9),
        user_id=user_id,
        email="other@example.com",
        display_name="Other",
        role_id=ProjectRoleId(7),
        is_owner=is_owner,
        status="active",
        joined_at=datetime.now(UTC),
    )


MEMBER = member()


# Routes ---------------------------------------------------------------------------


@pytest.fixture
def member_service(monkeypatch, granted):
    granted.add("project:manage_members")
    calls: list[tuple[Any, ...]] = []

    async def list_members(session, project_id):
        calls.append(("list", project_id))
        return [MEMBER]

    async def update_member(session, user_id, project_id, membership_id, data):
        calls.append(("update", user_id, project_id, membership_id, data.model_dump(exclude_unset=True)))
        return MEMBER

    async def remove_member(session, user_id, project_id, membership_id):
        calls.append(("remove", user_id, project_id, membership_id))

    for function in (list_members, update_member, remove_member):
        monkeypatch.setattr(f"app.features.projects.services.members.{function.__name__}", function)
    return calls


@pytest.fixture
def client(feature_client, member_service):
    return feature_client


def request(client, method, path="/projects/1/members", body=None):
    return client.request(method, path, headers=HEADERS, json=body)


OPERATIONS = [
    ("GET", "/projects/1/members", None),
    ("PATCH", "/projects/1/members/9", {"status": "suspended"}),
    ("DELETE", "/projects/1/members/9", None),
]


def test_member_routes_reach_the_service_with_the_acting_user(client, member_service):
    assert request(client, "GET").json() == [msgspec.to_builtins(MEMBER)]
    assert request(client, "PATCH", "/projects/1/members/9", {"role_id": None}).status_code == 200
    assert request(client, "DELETE", "/projects/1/members/9").status_code == 204
    assert member_service == [
        ("list", 1),
        ("update", ACTOR, 1, 9, {"role_id": None}),
        ("remove", ACTOR, 1, 9),
    ]


@pytest.mark.parametrize("method,path,body", OPERATIONS)
def test_every_member_operation_requires_manage_members(client, member_service, granted, method, path, body):
    granted.discard("project:manage_members")
    granted.add("project:manage_roles")
    assert request(client, method, path, body).status_code == 403
    assert member_service == []


@pytest.mark.parametrize("method,path,body", OPERATIONS)
@pytest.mark.parametrize("authorization,status", [(None, 401), ("Bearer machine", 403)])
def test_member_operations_require_a_user(client, member_service, method, path, body, authorization, status):
    headers = {"Authorization": authorization} if authorization else {}
    assert client.request(method, path, headers=headers, json=body).status_code == status
    assert member_service == []


@pytest.mark.parametrize(
    "method,path,body",
    [
        ("PATCH", "/projects/1/members/9", {}),
        ("PATCH", "/projects/1/members/9", {"status": None}),
        ("PATCH", "/projects/1/members/9", {"status": "banned"}),
        ("PATCH", "/projects/1/members/9", {"user_id": str(OTHER)}),
        ("PATCH", "/projects/1/members/0", {"status": "active"}),
        ("DELETE", "/projects/1/members/-1", None),
    ],
)
def test_member_requests_are_validated_at_the_boundary(client, member_service, method, path, body):
    assert request(client, method, path, body).status_code == 400
    assert member_service == []


@pytest.mark.parametrize(
    "method,error,status",
    [
        ("PATCH", MemberNotFoundError, 404),
        ("PATCH", ProjectRoleNotFoundError, 404),
        ("PATCH", MemberSelfActionError, 422),
        ("PATCH", OwnerProtectedError, 422),
        ("DELETE", MemberSelfActionError, 422),
        ("DELETE", OwnerProtectedError, 422),
    ],
)
def test_member_failures_map_to_problem_responses(client, monkeypatch, method, error, status):
    async def fail(*args):
        raise error

    operation = {"PATCH": "update_member", "DELETE": "remove_member"}[method]
    monkeypatch.setattr(f"app.features.projects.services.members.{operation}", fail)
    response = request(client, method, "/projects/1/members/9", {"status": "active"} if method == "PATCH" else None)
    assert response.status_code == status
    assert response.json()["detail"] == error.detail


def test_membership_id_is_a_positive_path_parameter(client):
    parameters = client.get("/schema/openapi.json").json()["paths"]["/projects/{project_id}/members/{membership_id}"]["patch"]["parameters"]
    assert {parameter["name"]: parameter["schema"]["exclusiveMinimum"] for parameter in parameters} == {"project_id": 0, "membership_id": 0}


# Service --------------------------------------------------------------------------


@pytest.fixture
def member_repository(monkeypatch):
    """The repository the member service uses, over one stored membership."""
    state: dict[str, Any] = {"member": member(), "role": False, "calls": []}

    async def get_member(session, project_id, membership_id):
        state["calls"].append("get member")
        return state["member"]

    async def is_system_role(session, project_id, role_id):
        state["calls"].append("get role")
        return state["role"]

    async def update_member(session, project_id, membership_id, data):
        state["calls"].append("update")

    async def delete_member(session, project_id, membership_id):
        state["calls"].append("delete")
        return state["member"] is not None

    for function in (get_member, update_member, delete_member):
        monkeypatch.setattr(f"app.features.projects.repositories.members.{function.__name__}", function)
    monkeypatch.setattr("app.features.projects.repositories.roles.is_system_role", is_system_role)
    return state


def update(transaction, data, actor=ACTOR):
    return asyncio.run(service.update_member(transaction, actor, ProjectId(1), MembershipId(9), data))  # type: ignore[arg-type]


def remove(transaction, actor=ACTOR):
    return asyncio.run(service.remove_member(transaction, actor, ProjectId(1), MembershipId(9)))  # type: ignore[arg-type]


def test_a_member_is_updated_and_read_back(member_repository, transaction):
    updated = update(transaction, UpdateMemberRequest(role_id=ProjectRoleId(7), status="suspended"))
    assert updated == msgspec.structs.replace(member(), **{"joined_at": updated.joined_at})
    assert member_repository["calls"] == ["get member", "get role", "update", "get member"]
    assert transaction.outcome == "committed"


def test_clearing_a_role_assigns_nothing(member_repository, transaction):
    update(transaction, UpdateMemberRequest(role_id=None))
    assert member_repository["calls"] == ["get member", "update", "get member"]


def test_a_member_is_removed(member_repository, transaction):
    remove(transaction)
    assert member_repository["calls"] == ["get member", "delete"]
    assert transaction.outcome == "committed"


@pytest.mark.parametrize("operation", ["update", "remove"])
def test_members_cannot_change_or_remove_themselves(member_repository, transaction, operation):
    member_repository["member"] = member(ACTOR)
    with pytest.raises(MemberSelfActionError):
        update(transaction, UpdateMemberRequest(status="suspended")) if operation == "update" else remove(transaction)
    assert member_repository["calls"] == ["get member"]
    assert transaction.outcome == "rolled back"


@pytest.mark.parametrize("operation", ["update", "remove"])
def test_a_membership_outside_the_project_is_not_found(member_repository, transaction, operation):
    member_repository["member"] = None
    with pytest.raises(MemberNotFoundError):
        update(transaction, UpdateMemberRequest(status="active")) if operation == "update" else remove(transaction)
    assert transaction.outcome == "rolled back"


@pytest.mark.parametrize(
    "data",
    [UpdateMemberRequest(role_id=ProjectRoleId(8)), UpdateMemberRequest(role_id=None), UpdateMemberRequest(status="suspended")],
    ids=["new role", "cleared role", "suspended"],
)
def test_the_owner_keeps_their_role_and_stays_active(member_repository, transaction, data):
    member_repository["member"] = member(is_owner=True)
    with pytest.raises(OwnerProtectedError):
        update(transaction, data)
    assert member_repository["calls"] == ["get member"]
    assert transaction.outcome == "rolled back"


def test_the_owner_may_be_set_active(member_repository, transaction):
    member_repository["member"] = member(is_owner=True)
    update(transaction, UpdateMemberRequest(status="active"))
    assert member_repository["calls"] == ["get member", "update", "get member"]


def test_the_owner_is_never_removed(member_repository, transaction):
    member_repository["member"] = member(is_owner=True)
    with pytest.raises(OwnerProtectedError):
        remove(transaction)
    assert member_repository["calls"] == ["get member"]


@pytest.mark.parametrize("role,error", [(True, OwnerProtectedError), (None, ProjectRoleNotFoundError)], ids=["system role", "missing role"])
def test_only_an_existing_custom_role_is_assigned(member_repository, transaction, role, error):
    member_repository["role"] = role
    with pytest.raises(error):
        update(transaction, UpdateMemberRequest(role_id=ProjectRoleId(8)))
    assert member_repository["calls"] == ["get member", "get role"]
    assert transaction.outcome == "rolled back"
