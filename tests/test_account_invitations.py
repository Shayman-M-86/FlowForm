"""Account invitations over HTTP: user-only routes, the public token preview,
typed inputs and problem responses. The queries run in
test_account_invitations_postgres.py."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import msgspec
import pytest

from app.features.account.errors import (
    AlreadyMemberError,
    EmailNotVerifiedError,
    InvitationNotFoundError,
    InvitationNotPendingError,
)
from app.features.account.schemas import InvitationPreviewResponse, MembershipResponse
from app.features.account.services.invitations import AccountInvitationService
from app.models.schema.types import UserId

ACTOR = UserId(UUID(int=101))
HEADERS = {"Authorization": f"Bearer {ACTOR}"}
TOKEN = "A" * 43
NOW = datetime.now(UTC)
MEMBERSHIP = MembershipResponse(id=4, project_id=1, role_id=11, status="active", joined_at=NOW)  # type: ignore[arg-type]
PREVIEW = InvitationPreviewResponse(email="ann@x.io", project_name="Study", invited_by_name=None, status="pending", expires_at=None)

USER_OPERATIONS = [
    ("GET", "/account/invitations"),
    ("POST", "/account/invitations/7/accept"),
    ("POST", "/account/invitations/7/decline"),
    ("POST", f"/account/invitations/resolve/{TOKEN}/accept"),
]


@pytest.fixture
def calls(monkeypatch):
    recorded: list[tuple[Any, ...]] = []

    async def list_invitations(self, session, user_id):
        recorded.append(("list", user_id))
        return []

    async def accept_invitation(self, session, user_id, invitation_id):
        recorded.append(("accept", user_id, invitation_id))
        return MEMBERSHIP

    async def decline_invitation(self, session, user_id, invitation_id):
        recorded.append(("decline", user_id, invitation_id))

    async def accept_invitation_by_token(self, session, user_id, token):
        recorded.append(("accept by token", user_id, token))
        return MEMBERSHIP

    async def preview_invitation(session, token):
        recorded.append(("preview", token))
        return PREVIEW

    for function in (list_invitations, accept_invitation, decline_invitation, accept_invitation_by_token):
        monkeypatch.setattr(AccountInvitationService, function.__name__, function)
    monkeypatch.setattr("app.features.account.services.invitations.preview_invitation", preview_invitation)
    return recorded


def test_routes_reach_the_service_as_the_acting_user(feature_client, calls):
    assert feature_client.get("/account/invitations", headers=HEADERS).json() == []
    accepted = feature_client.post("/account/invitations/7/accept", headers=HEADERS)
    assert (accepted.status_code, accepted.json()) == (200, msgspec.to_builtins(MEMBERSHIP))
    assert feature_client.post("/account/invitations/7/decline", headers=HEADERS).status_code == 204
    assert feature_client.post(f"/account/invitations/resolve/{TOKEN}/accept", headers=HEADERS).status_code == 200
    assert calls == [("list", ACTOR), ("accept", ACTOR, 7), ("decline", ACTOR, 7), ("accept by token", ACTOR, TOKEN)]


def test_the_token_preview_is_public(feature_client, calls):
    response = feature_client.get(f"/account/invitations/resolve/{TOKEN}")
    assert (response.status_code, response.json()) == (200, msgspec.to_builtins(PREVIEW))
    assert calls == [("preview", TOKEN)]


@pytest.mark.parametrize("method,path", USER_OPERATIONS)
@pytest.mark.parametrize("authorization,status", [(None, 401), ("Bearer machine", 403)])
def test_the_other_operations_require_a_user(feature_client, calls, method, path, authorization, status):
    headers = {"Authorization": authorization} if authorization else {}
    assert feature_client.request(method, path, headers=headers).status_code == status
    assert calls == []


@pytest.mark.parametrize(
    "method,path",
    [
        ("POST", "/account/invitations/0/accept"),
        ("POST", "/account/invitations/-1/decline"),
        ("POST", "/account/invitations/resolve/not%20a%20token/accept"),
        ("GET", f"/account/invitations/resolve/{'A' * 65}"),
    ],
)
def test_ids_and_tokens_are_validated_at_the_boundary(feature_client, calls, method, path):
    assert feature_client.request(method, path, headers=HEADERS).status_code == 400
    assert calls == []


@pytest.mark.parametrize(
    "error,status",
    [(InvitationNotFoundError, 404), (InvitationNotPendingError, 409), (AlreadyMemberError, 409), (EmailNotVerifiedError, 422)],
)
def test_failures_map_to_problem_responses(feature_client, monkeypatch, error, status):
    async def fail(*args):
        raise error

    monkeypatch.setattr(AccountInvitationService, "accept_invitation", fail)
    response = feature_client.post("/account/invitations/7/accept", headers=HEADERS)
    assert (response.status_code, response.json()["detail"]) == (status, error.detail)
