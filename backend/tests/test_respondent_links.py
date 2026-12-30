"""Respondent link HTTP contracts, access grants and explicit account association."""

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from pydantic import SecretStr

from app.capabilities.survey_access.tokens import SurveyAccess
from app.capabilities.survey_invitations.tokens import SurveyInvitations
from app.capabilities.survey_invitations.welcome import SurveyIntro
from app.features.respondent import errors
from app.features.respondent.repositories import resolution as repository
from app.features.respondent.schemas import PublishedVersion, ResolvedSurveyResponse, RespondentSurvey, SurveyAccessToken
from app.features.respondent.services import resolution as service
from app.features.surveys.repositories.links import Link
from app.features.surveys.services.links import link_url
from app.models.schema.responses import stored_document
from app.models.schema.types import (
    ProjectId,
    ProtocolVersion,
    ResponseStoreId,
    SubjectId,
    SurveyId,
    SurveyKeyVersionId,
    SurveyLinkId,
    SurveyVersionId,
    UserId,
)
from tests.conftest import Transaction, connection

USER = UserId(UUID(int=11))
OTHER = UserId(UUID(int=12))
SUBJECT = SubjectId(UUID(int=21))
PREVIOUS = SubjectId(UUID(int=30))
NOW = datetime.now(UTC)
PATH = "/api/v1/respondent/links/resolve"
HEADERS = {"Authorization": f"Bearer {USER}"}
TOKEN = "a.b.c"
SECRET = SecretStr("s" * 32)
SERVICE = service.RespondentLinkService(SurveyInvitations(SECRET), SurveyAccess(SECRET))


def entry(authenticated=False, assigned=False, owner=None, count=0):
    return repository.LinkedEntry(
        project_id=ProjectId(1),
        survey_id=SurveyId(2),
        title="Study",
        response_store_id=ResponseStoreId(3),
        version_id=SurveyVersionId(4),
        content_json='{"title": "Study", "sections": []}',
        answer_definitions="compiled-definitions",
        key_version=SurveyKeyVersionId(1),
        protocol_version=ProtocolVersion(1),
        public_key=b"E" * 1216,
        linkage_public_key=b"L" * 1216,
        link_id=SurveyLinkId(UUID(int=1)),
        assigned_subject_id=SUBJECT if assigned else None,
        assigned_user_id=owner,
        require_authentication=authenticated,
        is_active=True,
        expires_at=None,
        completion_count=count,
    )


# ---- HTTP ----


@pytest.fixture
def http_calls(monkeypatch):
    calls: list[tuple] = []
    data = entry()

    async def resolve_link(self, session, user_id, cache, invitation):
        calls.append((user_id, invitation))
        assert data.content_json is not None
        return ResolvedSurveyResponse(
            survey=RespondentSurvey(data.survey_id, data.title),
            published_version=PublishedVersion(version_id=SurveyVersionId(4), content=stored_document(data.content_json)),
            access=SurveyAccessToken(token="issued-access", expires_at=NOW + timedelta(seconds=300)),
        )

    monkeypatch.setattr(service.RespondentLinkService, "resolve_link", resolve_link)
    return calls


def test_resolution_accepts_anonymous_and_authenticated_people_without_setting_a_cookie(feature_client, http_calls):
    for headers in ({}, HEADERS, {**HEADERS, "Cookie": "flowform_subject_recognition=existing"}):
        response = feature_client.post(PATH, json={"invitation": TOKEN}, headers=headers)
        assert response.status_code == 200
        assert response.json() == {
            "survey": {"id": 2, "title": "Study"},
            "published_version": {"version_id": 4, "content": {"title": "Study", "sections": []}},
            "access": response.json()["access"],
        }
        assert response.headers["cache-control"] == "no-store"
        assert "set-cookie" not in response.headers
    assert http_calls == [(None, TOKEN), (USER, TOKEN), (USER, TOKEN)]


def test_bad_credentials_and_invalid_requests_never_reach_the_service(feature_client, http_calls):
    for authorization, status in [("Bearer machine", 403), ("Basic credentials", 401), ("Bearer invalid", 401), ("", 401)]:
        assert feature_client.post(PATH, json={"invitation": TOKEN}, headers={"Authorization": authorization}).status_code == status
    for payload in [{}, {"invitation": TOKEN, "user_id": str(OTHER)}]:
        assert feature_client.post(PATH, json=payload, headers=HEADERS).status_code == 400
    assert http_calls == []


def test_access_failures_use_problem_responses(feature_client, monkeypatch):
    cases = [
        (errors.LinkNotFoundError, 404),
        (errors.LinkAuthRequiredError, 401),
        (errors.LinkInactiveError, 403),
        (errors.LinkExpiredError, 403),
        (errors.LinkAlreadyUsedError, 403),
        (errors.LinkAccountMismatchError, 403),
        (errors.LinkEmailMismatchError, 403),
        (errors.AccountAssociationRequiredError, 409),
        (errors.SurveyNotPublishedError, 404),
        (errors.SurveyNoResponseStoreError, 422),
    ]
    for error, status in cases:

        async def fail(*args, error=error):
            raise error

        monkeypatch.setattr(service.RespondentLinkService, "resolve_link", fail)
        response = feature_client.post(PATH, json={"invitation": TOKEN})
        assert response.status_code == status, error
        assert response.headers["content-type"].startswith("application/problem+json")
        assert response.json()["detail"] == error.detail


@pytest.mark.parametrize(
    "authenticated,assigned,caller,owner",
    [
        (False, False, USER, None),
        (False, True, USER, None),
        (True, False, USER, None),
        (True, True, USER, USER),
    ],
)
def test_resolution_signs_only_the_required_identity(monkeypatch, survey_key_cache, authenticated, assigned, caller, owner):
    data = entry(authenticated, assigned, owner)
    monkeypatch.setattr(repository, "get_entry", AsyncMock(return_value=data))
    invitation = fragment_invitation(data)
    resolved = asyncio.run(SERVICE.resolve_link(connection(Transaction()), caller, survey_key_cache, invitation))
    claims = SERVICE.access.verify(resolved.access.token)
    assert claims.user_id == (caller if authenticated else None)
    assert claims.assigned_subject_id == (SUBJECT if assigned else None)
    assert not hasattr(claims, "identity")
    assert data.completion_count == 0


def fragment_invitation(data):
    link = Link(
        id=data.link_id,
        is_active=data.is_active,
        expires_at=data.expires_at,
        completion_count=data.completion_count,
        emailed_at=None,
        created_at=NOW,
        assigned_subject_email=None,
        assigned_subject_user_id=data.assigned_user_id,
        project_id=data.project_id,
        survey_id=data.survey_id,
        name="Invitation",
        assignment_source="manual",
        assigned_subject_id=data.assigned_subject_id,
        require_authentication=data.require_authentication,
    )
    return link_url(link, "https://app.test/respond", SurveyIntro("Study", None), SERVICE.invitations).split("#invitation=")[1].split("&")[0]


@pytest.mark.parametrize("count,assigned,refused", [(0, True, False), (1, True, True), (5, False, False)])
def test_only_completed_assigned_links_deny_resolution(monkeypatch, survey_key_cache, count, assigned, refused):

    data = entry(assigned=assigned, count=count)
    monkeypatch.setattr(repository, "get_entry", AsyncMock(return_value=data))
    call = SERVICE.resolve_link(connection(Transaction()), None, survey_key_cache, fragment_invitation(data))
    if refused:
        with pytest.raises(errors.LinkAlreadyUsedError):
            asyncio.run(call)
    else:
        asyncio.run(call)


@pytest.mark.parametrize(
    "owner,verified,email,error",
    [
        (None, True, "ann@x.io", None),
        (USER, False, "other@x.io", None),
        (OTHER, True, "ann@x.io", errors.LinkAccountMismatchError),
        (None, False, "ann@x.io", errors.LinkEmailMismatchError),
        (None, True, "other@x.io", errors.LinkEmailMismatchError),
    ],
)
def test_association_is_explicit_verified_and_idempotent(monkeypatch, owner, verified, email, error):

    data = entry(True, True, owner)
    row = repository.Association(
        project_id=data.project_id,
        survey_id=data.survey_id,
        assigned_subject_id=SUBJECT,
        assigned_user_id=owner,
        require_authentication=True,
        is_active=True,
        expires_at=None,
        completion_count=0,
        canonical_subject_id=None,
        contact_email="ann@x.io",
        email_verified=verified,
        email=email,
    )
    monkeypatch.setattr(repository, "association", AsyncMock(return_value=row))
    write = AsyncMock()
    monkeypatch.setattr(repository, "associate_account", write)
    call = SERVICE.associate(connection(Transaction()), USER, fragment_invitation(data))
    if error:
        with pytest.raises(error):
            asyncio.run(call)
        write.assert_not_awaited()
    else:
        asyncio.run(call)
        if owner is None:
            assert write.await_count == 1
            assert write.await_args is not None
            assert write.await_args.args[1:] == (USER, data.link_id, row)
        else:
            write.assert_not_awaited()
    assert data.completion_count == 0
