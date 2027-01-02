"""Project members: HTTP contracts, the manage-members permission, and the
self-action and owner protections."""

import asyncio
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import msgspec
import pytest

from app.features.projects.errors import MemberNotFoundError, MemberSelfActionError, OwnerProtectedError, ProjectRoleNotFoundError
from app.features.projects.schemas import MemberResponse, SurveyAssignmentResponse, UpdateMemberRequest
from app.features.projects.services import members as service
from app.models.schema.types import MembershipId, ProjectId, ProjectRoleId, SurveyId, SurveyRoleId, UserId
from tests.conftest import Transaction, connection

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


def request(client, method, path="/api/v1/projects/1/members", body=None):
    return client.request(method, path, headers=HEADERS, json=body)


def test_member_routes_reach_the_service_with_the_acting_user(client, member_service):
    assert request(client, "GET").json() == [msgspec.to_builtins(MEMBER)]
    assert request(client, "PATCH", "/api/v1/projects/1/members/9", {"role_id": None}).status_code == 200
    assert request(client, "DELETE", "/api/v1/projects/1/members/9").status_code == 204
    assert member_service == [
        ("list", 1),
        ("update", ACTOR, 1, 9, {"role_id": None}),
        ("remove", ACTOR, 1, 9),
    ]


def test_member_operations_require_a_user_manage_members_and_valid_input(client, member_service, granted):
    operations = [
        ("GET", "/api/v1/projects/1/members", None),
        ("PATCH", "/api/v1/projects/1/members/9", {"status": "suspended"}),
        ("DELETE", "/api/v1/projects/1/members/9", None),
    ]
    for method, path, body in operations:
        assert client.request(method, path, json=body).status_code == 401
        assert client.request(method, path, headers={"Authorization": "Bearer machine"}, json=body).status_code == 403
    for method, path, body in [
        ("PATCH", "/api/v1/projects/1/members/9", {}),
        ("PATCH", "/api/v1/projects/1/members/9", {"status": None}),
        ("PATCH", "/api/v1/projects/1/members/9", {"status": "banned"}),
        ("PATCH", "/api/v1/projects/1/members/9", {"user_id": str(OTHER)}),
        ("PATCH", "/api/v1/projects/1/members/0", {"status": "active"}),
        ("DELETE", "/api/v1/projects/1/members/-1", None),
    ]:
        assert request(client, method, path, body).status_code == 400, (method, path, body)
    granted.discard("project:manage_members")
    granted.add("project:manage_roles")
    for method, path, body in operations:
        assert request(client, method, path, body).status_code == 403
    assert member_service == []


def test_member_failures_map_to_problem_responses(client, monkeypatch):
    for method, error, status in [
        ("PATCH", MemberNotFoundError, 404),
        ("PATCH", ProjectRoleNotFoundError, 404),
        ("PATCH", MemberSelfActionError, 422),
        ("PATCH", OwnerProtectedError, 422),
        ("DELETE", MemberSelfActionError, 422),
        ("DELETE", OwnerProtectedError, 422),
    ]:

        async def fail(*args, error=error):
            raise error

        operation = {"PATCH": "update_member", "DELETE": "remove_member"}[method]
        monkeypatch.setattr(f"app.features.projects.services.members.{operation}", fail)
        response = request(client, method, "/api/v1/projects/1/members/9", {"status": "active"} if method == "PATCH" else None)
        assert (response.status_code, response.json()["detail"]) == (status, error.detail)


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
    return asyncio.run(service.update_member(connection(transaction), actor, ProjectId(1), MembershipId(9), data))


def remove(transaction, actor=ACTOR):
    return asyncio.run(service.remove_member(connection(transaction), actor, ProjectId(1), MembershipId(9)))


def test_a_member_is_updated_and_read_back_or_removed(member_repository):
    transaction = Transaction()
    updated = update(transaction, UpdateMemberRequest(role_id=ProjectRoleId(7), status="suspended"))
    assert updated == msgspec.structs.replace(member(), **{"joined_at": updated.joined_at})
    assert member_repository["calls"] == ["get member", "get role", "update", "get member"]
    assert transaction.outcome == "committed"

    member_repository["calls"].clear()
    update(Transaction(), UpdateMemberRequest(role_id=None))
    assert member_repository["calls"] == ["get member", "update", "get member"], "clearing a role assigns nothing"

    member_repository["calls"].clear()
    transaction = Transaction()
    remove(transaction)
    assert member_repository["calls"] == ["get member", "delete"]
    assert transaction.outcome == "committed"


def test_refused_member_changes_roll_back_after_reading_only_the_member(member_repository):
    owner, me = member(is_owner=True), member(ACTOR)
    cases = [
        (me, lambda t: update(t, UpdateMemberRequest(status="suspended")), MemberSelfActionError),
        (me, remove, MemberSelfActionError),
        (None, lambda t: update(t, UpdateMemberRequest(status="active")), MemberNotFoundError),
        (owner, lambda t: update(t, UpdateMemberRequest(role_id=ProjectRoleId(8))), OwnerProtectedError),
        (owner, lambda t: update(t, UpdateMemberRequest(role_id=None)), OwnerProtectedError),
        (owner, lambda t: update(t, UpdateMemberRequest(status="suspended")), OwnerProtectedError),
        (owner, remove, OwnerProtectedError),
    ]
    for stored, operation, error in cases:
        member_repository["member"], member_repository["calls"] = stored, []
        transaction = Transaction()
        with pytest.raises(error):
            operation(transaction)
        assert member_repository["calls"] == ["get member"], error
        assert transaction.outcome == "rolled back"
    member_repository["member"] = None
    with pytest.raises(MemberNotFoundError):
        remove(Transaction())


def test_the_owner_may_be_set_active(member_repository, transaction):
    member_repository["member"] = member(is_owner=True)
    update(transaction, UpdateMemberRequest(status="active"))
    assert member_repository["calls"] == ["get member", "update", "get member"]


def test_only_an_existing_custom_role_is_assigned(member_repository):
    for role, error in [(True, OwnerProtectedError), (None, ProjectRoleNotFoundError)]:
        member_repository["role"], member_repository["calls"] = role, []
        transaction = Transaction()
        with pytest.raises(error):
            update(transaction, UpdateMemberRequest(role_id=ProjectRoleId(8)))
        assert member_repository["calls"] == ["get member", "get role"]
        assert transaction.outcome == "rolled back"


def test_project_survey_assignments_require_manage_members(client, granted, monkeypatch):
    async def assignments(conn, project_id):
        assert project_id == 1
        return [SurveyAssignmentResponse(SurveyId(3), MembershipId(9), SurveyRoleId(2))]

    monkeypatch.setattr(service, "list_project_assignments", assignments)
    path = "/api/v1/projects/1/survey-assignments"
    assert request(client, "GET", path).json() == [{"survey_id": 3, "membership_id": 9, "role_id": 2}]
    granted.clear()
    assert request(client, "GET", path).status_code == 403
