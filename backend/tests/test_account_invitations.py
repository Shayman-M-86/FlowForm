"""Account invitations over HTTP: user-only routes, the public token preview,
typed inputs and problem responses. The queries run in
test_account_invitations_postgres.py."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import msgspec
import pytest

from app.features.account.errors import AlreadyMemberError, EmailNotVerifiedError, InvitationUnavailableError
from app.features.account.schemas import InvitationPreviewResponse, MembershipResponse
from app.features.account.services.invitations import AccountInvitationService
from app.models.schema.types import MembershipId, ProjectId, ProjectRoleId, UserId

ACTOR = UserId(UUID(int=101))
HEADERS = {"Authorization": f"Bearer {ACTOR}"}
TOKEN = "A" * 43
NOW = datetime.now(UTC)
MEMBERSHIP = MembershipResponse(id=MembershipId(4), project_id=ProjectId(1), role_id=ProjectRoleId(11), status="active", joined_at=NOW)
PREVIEW = InvitationPreviewResponse(email="ann@x.io", project_name="Study", invited_by_name=None, status="pending", expires_at=None)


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


def test_routes_reach_the_service_as_the_acting_user_and_the_preview_is_public(feature_client, calls):
    assert feature_client.get("/api/v1/account/invitations", headers=HEADERS).json() == []
    accepted = feature_client.post("/api/v1/account/invitations/7/accept", headers=HEADERS)
    assert (accepted.status_code, accepted.json()) == (200, msgspec.to_builtins(MEMBERSHIP))
    assert feature_client.post("/api/v1/account/invitations/7/decline", headers=HEADERS).status_code == 204
    assert feature_client.post(f"/api/v1/account/invitations/resolve/{TOKEN}/accept", headers=HEADERS).status_code == 200
    preview = feature_client.get(f"/api/v1/account/invitations/resolve/{TOKEN}")
    assert (preview.status_code, preview.json()) == (200, msgspec.to_builtins(PREVIEW))
    assert calls == [("list", ACTOR), ("accept", ACTOR, 7), ("decline", ACTOR, 7), ("accept by token", ACTOR, TOKEN), ("preview", TOKEN)]


def test_users_and_valid_input_are_required_before_the_service(feature_client, calls):
    for method, path in [
        ("GET", "/api/v1/account/invitations"),
        ("POST", "/api/v1/account/invitations/7/accept"),
        ("POST", "/api/v1/account/invitations/7/decline"),
        ("POST", f"/api/v1/account/invitations/resolve/{TOKEN}/accept"),
    ]:
        assert feature_client.request(method, path).status_code == 401, path
        assert feature_client.request(method, path, headers={"Authorization": "Bearer machine"}).status_code == 403, path
    for method, path in [
        ("POST", "/api/v1/account/invitations/0/accept"),
        ("POST", "/api/v1/account/invitations/-1/decline"),
        ("POST", "/api/v1/account/invitations/resolve/not%20a%20token/accept"),
        ("GET", f"/api/v1/account/invitations/resolve/{'A' * 65}"),
    ]:
        assert feature_client.request(method, path, headers=HEADERS).status_code == 400, path
    assert calls == []


def test_failures_map_to_problem_responses(feature_client, monkeypatch):
    for error, status in [(InvitationUnavailableError, 409), (AlreadyMemberError, 409), (EmailNotVerifiedError, 422)]:

        async def fail(*args, error=error):
            raise error

        monkeypatch.setattr(AccountInvitationService, "accept_invitation", fail)
        response = feature_client.post("/api/v1/account/invitations/7/accept", headers=HEADERS)
        assert (response.status_code, response.json()["detail"]) == (status, error.detail)
