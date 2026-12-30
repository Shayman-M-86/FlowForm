"""Project invitations: HTTP contracts, the manage-members permission, and the
member, pending, role and revocation rules."""

import asyncio
from datetime import UTC, datetime
from hashlib import sha256
from types import SimpleNamespace
from typing import Any, cast
from uuid import UUID

import msgspec
import pytest

from app.capabilities.email.errors import EmailSendError
from app.capabilities.email.service import EmailService
from app.features.projects.errors import (
    InvitationAlreadyPendingError,
    InvitationNotFoundError,
    InvitationNotRevocableError,
    InviteeAlreadyMemberError,
    OwnerRoleNotAssignableError,
    ProjectNotFoundError,
    ProjectRoleNotFoundError,
)
from app.features.projects.schemas import InvitationResponse, SendInvitationRequest
from app.features.projects.services.invitations import InvitationService
from app.models.schema.types import InvitationId, ProjectId, ProjectRoleId, UserId
from tests.conftest import Transaction, connection

ACTOR = UserId(UUID(int=101))
HEADERS = {"Authorization": f"Bearer {ACTOR}"}
INVITATION = InvitationResponse(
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


def request(client, method, path="/api/v1/projects/1/invitations", body=None):
    return client.request(method, path, headers=HEADERS, json=body)


def test_invitation_routes_reach_the_service_with_the_acting_user(client, invitation_service):
    assert request(client, "GET").json() == [msgspec.to_builtins(INVITATION)]
    sent = request(client, "POST", body={"email": "new@example.com", "role_id": 7})
    assert (sent.status_code, sent.json()) == (201, msgspec.to_builtins(INVITATION))
    assert request(client, "DELETE", "/api/v1/projects/1/invitations/5").status_code == 204
    assert invitation_service == [
        ("list", 1),
        ("send", ACTOR, 1, {"email": "new@example.com", "role_id": 7}),
        ("revoke", 1, 5),
    ]


def test_invitation_operations_require_a_user_manage_members_and_valid_input(client, invitation_service, granted):
    operations = [
        ("GET", "/api/v1/projects/1/invitations", None),
        ("POST", "/api/v1/projects/1/invitations", {"email": "new@example.com"}),
        ("DELETE", "/api/v1/projects/1/invitations/5", None),
    ]
    for method, path, body in operations:
        assert client.request(method, path, json=body).status_code == 401
        assert client.request(method, path, headers={"Authorization": "Bearer machine"}, json=body).status_code == 403
    for method, path, body in [
        ("POST", "/api/v1/projects/1/invitations", {}),
        ("POST", "/api/v1/projects/1/invitations", {"email": "not-an-email"}),
        ("POST", "/api/v1/projects/1/invitations", {"email": "new@example.com", "status": "accepted"}),
        ("DELETE", "/api/v1/projects/1/invitations/0", None),
    ]:
        assert request(client, method, path, body).status_code == 400, (method, path, body)
    granted.discard("project:manage_members")
    granted.add("project:manage_roles")
    for method, path, body in operations:
        assert request(client, method, path, body).status_code == 403
    assert invitation_service == []


def test_invitation_failures_map_to_problem_responses(client, monkeypatch):
    for method, error, status in [
        ("POST", ProjectNotFoundError, 404),
        ("POST", ProjectRoleNotFoundError, 404),
        ("POST", OwnerRoleNotAssignableError, 422),
        ("POST", InviteeAlreadyMemberError, 409),
        ("POST", InvitationAlreadyPendingError, 409),
        ("POST", EmailSendError, 503),
        ("DELETE", InvitationNotFoundError, 404),
        ("DELETE", InvitationNotRevocableError, 409),
    ]:

        async def fail(*args, error=error):
            raise error

        operation = {"POST": "send_invitation", "DELETE": "revoke_invitation"}[method]
        monkeypatch.setattr(InvitationService, operation, fail)
        path = "/api/v1/projects/1/invitations" + ("/5" if method == "DELETE" else "")
        response = request(client, method, path, {"email": "new@example.com"} if method == "POST" else None)
        assert (response.status_code, response.json()["detail"]) == (status, error.detail)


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
    return InvitationService(cast(EmailService, email), "https://app.flowform.test/")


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
        monkeypatch.setattr(f"app.features.projects.repositories.invitations.{function.__name__}", function)
    return state


def send(invitations, transaction, role_id=None):
    data = SendInvitationRequest(email="new@example.com", role_id=role_id)
    return asyncio.run(invitations.send_invitation(connection(transaction), ACTOR, ProjectId(1), data))


def revoke(invitations, transaction):
    return asyncio.run(invitations.revoke_invitation(connection(transaction), ProjectId(1), InvitationId(5)))


def test_an_inserted_invitation_is_emailed_with_its_token(invitations, invitation_repository, email, transaction):
    assert send(invitations, transaction, ProjectRoleId(7)) == INVITATION
    [message] = email.sent
    assert (message["to"], message["project_name"], message["inviter_name"]) == ("new@example.com", "Study", "Actor")
    token = message["invite_url"].removeprefix("https://app.flowform.test/invitations/")
    assert len(token) >= 32
    assert invitation_repository["token_hash"] == sha256(token.encode()).hexdigest() != token
    assert transaction.outcome == "committed"
    invitation_repository["facts"] = SimpleNamespace(**{**vars(FACTS), "role_is_system": None})
    assert send(invitations, Transaction()) == INVITATION, "a send without a role ignores role facts"


def test_a_refused_send_keeps_and_emails_nothing(invitations, invitation_repository, email):
    for facts, role_id, error in [
        (None, None, ProjectNotFoundError),
        (SimpleNamespace(**{**vars(FACTS), "is_member": True}), None, InviteeAlreadyMemberError),
        (SimpleNamespace(**{**vars(FACTS), "role_is_system": None}), ProjectRoleId(7), ProjectRoleNotFoundError),
        (SimpleNamespace(**{**vars(FACTS), "role_is_system": True}), ProjectRoleId(7), OwnerRoleNotAssignableError),
    ]:
        invitation_repository["facts"] = facts
        transaction = Transaction()
        with pytest.raises(error):
            send(invitations, transaction, role_id)
        assert invitation_repository["calls"] == [] and email.sent == []
        assert transaction.outcome == "rolled back"

    invitation_repository["facts"], invitation_repository["inserted"], transaction = FACTS, None, Transaction()
    with pytest.raises(InvitationAlreadyPendingError):
        send(invitations, transaction)
    assert email.sent == [] and transaction.outcome == "rolled back"

    invitation_repository["inserted"], email.fail, transaction = INVITATION, True, Transaction()
    with pytest.raises(EmailSendError):
        send(invitations, transaction)
    assert transaction.outcome == "rolled back", "an invitation that cannot be emailed is not kept"


def test_only_a_pending_invitation_of_the_project_is_revoked(invitations, invitation_repository):
    transaction = Transaction()
    revoke(invitations, transaction)
    assert transaction.outcome == "committed"
    for revoked, error in [(None, InvitationNotFoundError), (False, InvitationNotRevocableError)]:
        invitation_repository["revoked"], transaction = revoked, Transaction()
        with pytest.raises(error):
            revoke(invitations, transaction)
        assert transaction.outcome == "rolled back"
