"""Project invitations: HTTP contracts, the manage-members permission, and the
member, pending, role and revocation rules."""

import asyncio
from datetime import UTC, datetime
from hashlib import sha256
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest

from app.capabilities.email.errors import EmailSendError
from app.features.project_invitations.errors import (
    AlreadyMemberError,
    InvitationAlreadyPendingError,
    InvitationNotFoundError,
    InvitationNotPendingError,
    InvitationProjectNotFoundError,
    InvitationRoleNotFoundError,
    OwnerRoleNotAssignableError,
)
from app.features.project_invitations.schemas import InvitationRead, SendInvitationRequest
from app.features.project_invitations.service import InvitationService
from app.models.schema.types import InvitationId, ProjectId, ProjectRoleId, UserId

ACTOR = UserId(UUID(int=101))
HEADERS = {"Authorization": f"Bearer {ACTOR}"}
INVITATION = InvitationRead(
    id=InvitationId(5),
    email="new@example.com",
    role_id=ProjectRoleId(7),
    message="Join us",
    invited_by_user_id=ACTOR,
    invited_by_name="Actor",
    created_at=datetime.now(UTC),
)


# Routes ---------------------------------------------------------------------------


@pytest.fixture
def invitation_service(monkeypatch, granted):
    granted.add("project:manage_members")
    calls: list[tuple[Any, ...]] = []

    async def list_invitations(self, session, project_id):
        calls.append(("list", project_id))
        return [INVITATION]

    async def send_invitation(self, session, user_id, project_id, data):
        calls.append(("send", user_id, project_id, data.model_dump(exclude_unset=True)))
        return INVITATION

    async def revoke_invitation(self, session, project_id, invitation_id):
        calls.append(("revoke", project_id, invitation_id))

    for function in (list_invitations, send_invitation, revoke_invitation):
        monkeypatch.setattr(InvitationService, function.__name__, function)
    return calls


@pytest.fixture
def client(feature_client, invitation_service):
    return feature_client


def request(client, method, path="/projects/1/invitations", body=None):
    return client.request(method, path, headers=HEADERS, json=body)


OPERATIONS = [
    ("GET", "/projects/1/invitations", None),
    ("POST", "/projects/1/invitations", {"email": "new@example.com"}),
    ("DELETE", "/projects/1/invitations/5", None),
]


def test_invitation_routes_reach_the_service_with_the_acting_user(client, invitation_service):
    assert request(client, "GET").json() == [INVITATION.model_dump(mode="json")]
    sent = request(client, "POST", body={"email": "new@example.com", "role_id": 7})
    assert (sent.status_code, sent.json()) == (201, INVITATION.model_dump(mode="json"))
    assert request(client, "DELETE", "/projects/1/invitations/5").status_code == 204
    assert invitation_service == [
        ("list", 1),
        ("send", ACTOR, 1, {"email": "new@example.com", "role_id": 7}),
        ("revoke", 1, 5),
    ]


@pytest.mark.parametrize("method,path,body", OPERATIONS)
def test_every_invitation_operation_requires_manage_members(client, invitation_service, granted, method, path, body):
    granted.discard("project:manage_members")
    granted.add("project:manage_roles")
    assert request(client, method, path, body).status_code == 403
    assert invitation_service == []


@pytest.mark.parametrize("method,path,body", OPERATIONS)
@pytest.mark.parametrize("authorization,status", [(None, 401), ("Bearer machine", 403)])
def test_invitation_operations_require_a_user(client, invitation_service, method, path, body, authorization, status):
    headers = {"Authorization": authorization} if authorization else {}
    assert client.request(method, path, headers=headers, json=body).status_code == status
    assert invitation_service == []


@pytest.mark.parametrize(
    "method,path,body",
    [
        ("POST", "/projects/1/invitations", {}),
        ("POST", "/projects/1/invitations", {"email": "not-an-email"}),
        ("POST", "/projects/1/invitations", {"email": "new@example.com", "status": "accepted"}),
        ("DELETE", "/projects/1/invitations/0", None),
    ],
)
def test_invitation_requests_are_validated_at_the_boundary(client, invitation_service, method, path, body):
    assert request(client, method, path, body).status_code == 400
    assert invitation_service == []


@pytest.mark.parametrize(
    "method,error,status",
    [
        ("POST", InvitationProjectNotFoundError, 404),
        ("POST", InvitationRoleNotFoundError, 404),
        ("POST", OwnerRoleNotAssignableError, 422),
        ("POST", AlreadyMemberError, 409),
        ("POST", InvitationAlreadyPendingError, 409),
        ("POST", EmailSendError, 503),
        ("DELETE", InvitationNotFoundError, 404),
        ("DELETE", InvitationNotPendingError, 409),
    ],
)
def test_invitation_failures_map_to_problem_responses(client, monkeypatch, method, error, status):
    async def fail(*args):
        raise error

    operation = {"POST": "send_invitation", "DELETE": "revoke_invitation"}[method]
    monkeypatch.setattr(InvitationService, operation, fail)
    path = "/projects/1/invitations" + ("/5" if method == "DELETE" else "")
    response = request(client, method, path, {"email": "new@example.com"} if method == "POST" else None)
    assert response.status_code == status
    assert response.json()["detail"] == error.detail


def test_invitation_id_is_a_positive_path_parameter(client):
    parameters = client.get("/schema/openapi.json").json()["paths"]["/projects/{project_id}/invitations/{invitation_id}"]["delete"]["parameters"]
    assert {parameter["name"]: parameter["schema"]["exclusiveMinimum"] for parameter in parameters} == {"project_id": 0, "invitation_id": 0}


# Service --------------------------------------------------------------------------
# The queries themselves run against PostgreSQL in test_project_invitations_postgres.py.


class Email:
    """Records the messages the service sends; ``fail`` makes sending raise."""

    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.fail = False

    async def send(self, **message):
        if self.fail:
            raise EmailSendError
        self.sent.append(message)
        return "message-id"


@pytest.fixture
def email():
    return Email()


@pytest.fixture
def invitations(email):
    return InvitationService(email, "https://app.flowform.test/")  # type: ignore[arg-type]


FACTS = SimpleNamespace(project_name="Study", is_member=False, role_is_system=False)


@pytest.fixture
def invitation_repository(monkeypatch):
    """The repository's answers: ``facts`` and ``inserted`` for a send,
    ``revoked`` for a revoke. ``calls`` records the writes attempted."""
    state: dict[str, Any] = {"facts": FACTS, "inserted": INVITATION, "revoked": True, "calls": []}

    async def get_send_facts(session, project_id, data):
        return state["facts"]

    async def insert_invitation(session, user_id, project_id, data, token_hash):
        state["calls"].append("insert")
        state["token_hash"] = token_hash
        return state["inserted"]

    async def revoke_pending(session, project_id, invitation_id):
        return state["revoked"]

    for function in (get_send_facts, insert_invitation, revoke_pending):
        monkeypatch.setattr(f"app.features.project_invitations.repository.{function.__name__}", function)
    return state


def send(invitations, transaction, role_id=None):
    data = SendInvitationRequest(email="new@example.com", role_id=role_id)
    return asyncio.run(invitations.send_invitation(transaction, ACTOR, ProjectId(1), data))


def revoke(invitations, transaction):
    return asyncio.run(invitations.revoke_invitation(transaction, ProjectId(1), InvitationId(5)))


def test_an_inserted_invitation_is_emailed_with_its_token(invitations, invitation_repository, email, transaction):
    assert send(invitations, transaction, ProjectRoleId(7)) == INVITATION
    [message] = email.sent
    assert (message["to"], message["project_name"], message["inviter_name"]) == ("new@example.com", "Study", "Actor")
    token = message["invite_url"].removeprefix("https://app.flowform.test/invitations/")
    assert len(token) >= 32
    assert invitation_repository["token_hash"] == sha256(token.encode()).hexdigest() != token
    assert transaction.outcome == "committed"


@pytest.mark.parametrize(
    "facts,role_id,error",
    [
        (None, None, InvitationProjectNotFoundError),
        (SimpleNamespace(**{**vars(FACTS), "is_member": True}), None, AlreadyMemberError),
        (SimpleNamespace(**{**vars(FACTS), "role_is_system": None}), ProjectRoleId(7), InvitationRoleNotFoundError),
        (SimpleNamespace(**{**vars(FACTS), "role_is_system": True}), ProjectRoleId(7), OwnerRoleNotAssignableError),
    ],
    ids=["missing project", "already a member", "missing role", "owner role"],
)
def test_a_send_the_facts_refuse_inserts_nothing(invitations, invitation_repository, email, transaction, facts, role_id, error):
    invitation_repository["facts"] = facts
    with pytest.raises(error):
        send(invitations, transaction, role_id)
    assert invitation_repository["calls"] == []
    assert email.sent == []
    assert transaction.outcome == "rolled back"


def test_a_send_without_a_role_ignores_role_facts(invitations, invitation_repository, transaction):
    invitation_repository["facts"] = SimpleNamespace(**{**vars(FACTS), "role_is_system": None})
    assert send(invitations, transaction) == INVITATION


def test_an_address_with_a_pending_invitation_is_refused(invitations, invitation_repository, email, transaction):
    invitation_repository["inserted"] = None
    with pytest.raises(InvitationAlreadyPendingError):
        send(invitations, transaction)
    assert email.sent == []
    assert transaction.outcome == "rolled back"


def test_an_invitation_that_cannot_be_emailed_is_not_kept(invitations, invitation_repository, email, transaction):
    email.fail = True
    with pytest.raises(EmailSendError):
        send(invitations, transaction)
    assert transaction.outcome == "rolled back"


def test_a_pending_invitation_is_revoked(invitations, invitation_repository, transaction):
    revoke(invitations, transaction)
    assert transaction.outcome == "committed"


@pytest.mark.parametrize("revoked,error", [(None, InvitationNotFoundError), (False, InvitationNotPendingError)])
def test_only_a_pending_invitation_of_the_project_is_revoked(invitations, invitation_repository, transaction, revoked, error):
    invitation_repository["revoked"] = revoked
    with pytest.raises(error):
        revoke(invitations, transaction)
    assert transaction.outcome == "rolled back"
