"""Respondent link HTTP contracts and access/account/recognition workflows.

Repositories are faked; database integration remains deferred.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID

import pytest
from pydantic import SecretStr

from app.capabilities.encryption.errors import SubmissionUnavailable, UnsupportedDefinitionError
from app.capabilities.survey_access.tokens import BindSubject, CreateSubject, ReuseSubject, RotateRecognition, SurveyAccess
from app.capabilities.survey_invitations.tokens import SurveyInvitations
from app.capabilities.survey_invitations.welcome import SurveyIntro
from app.features.respondent import errors
from app.features.respondent.repositories import resolution as repository
from app.features.respondent.schemas import PublishedVersion, ResolvedSurveyResponse, RespondentSurvey, SurveyAccessToken
from app.features.respondent.services import resolution as service
from app.features.respondent.services.identity import COOKIE_NAME
from app.features.surveys.services.links import link_url
from app.helpers import decode_base64url
from app.models.orm import SurveyLink
from app.models.schema.responses import from_row, stored_document
from app.models.schema.types import ProjectId, SubjectId, SurveyId, SurveyLinkId, SurveyVersionId, UserId
from tests.conftest import Transaction, session

USER = UserId(UUID(int=11))
OTHER = UserId(UUID(int=12))
SUBJECT = SubjectId(UUID(int=21))
PREVIOUS = SubjectId(UUID(int=30))
NOW = datetime.now(UTC)
PATH = "/respondent/links/resolve"
HEADERS = {"Authorization": f"Bearer {USER}"}
TOKEN = "a.b.c"
SECRET = SecretStr("s" * 32)
SERVICE = service.RespondentLinkService(SurveyInvitations(SECRET), SurveyAccess(SECRET))


def entry():
    """The link, survey, published version and key as the repository reads them."""
    link = SurveyLink(
        project_id=ProjectId(1),
        survey_id=SurveyId(2),
        token=TOKEN,
        name="Invitation",
        is_active=True,
        link_type="general",
        assignment_source="manual",
        assigned_subject_id=None,
        expires_at=None,
        used_at=None,
        emailed_at=None,
    )
    link.id, link.created_at = SurveyLinkId(UUID(int=1)), NOW
    survey = SimpleNamespace(
        id=2,
        project_id=1,
        title="Study",
        visibility="link_only",
        public_slug=None,
        default_response_store_id=3,
        published_version_id=4,
        created_at=NOW,
        updated_at=NOW,
    )
    version = SimpleNamespace(id=4, status="published", deleted_at=None, answer_definitions="compiled-definitions")
    key = SimpleNamespace(survey_id=2, version=1, protocol_version=1, public_key=b"E" * 1216, linkage_public_key=b"L" * 1216)
    # The published document as Postgres returns jsonb text: read without the parsed column.
    return SimpleNamespace(
        SurveyLink=link,
        Survey=survey,
        SurveyVersion=version,
        SurveyKeyVersion=key,
        content_json='{"title": "Study", "sections": []}',
        subject=SimpleNamespace(id=SUBJECT, project_id=1, user_id=None, contact_email="ann@x.io", canonical_subject_id=None, subject_code="subject"),
        previous=None,
        recognition=None,
        account_email="ANN@x.io",
        missing=False,
    )


# ---- HTTP ----


@pytest.fixture
def http_calls(monkeypatch):
    calls: list[tuple] = []
    data = entry()

    async def resolve_link(self, session, user_id, cache, invitation, recognition_token):
        calls.append((user_id, invitation, recognition_token))
        return ResolvedSurveyResponse(
            survey=from_row(RespondentSurvey, data.Survey),
            published_version=PublishedVersion(version_id=SurveyVersionId(4), content=stored_document(data.content_json)),
            access=SurveyAccessToken(token="issued-access", expires_at=NOW + timedelta(seconds=300)),
        )

    monkeypatch.setattr(service.RespondentLinkService, "resolve_link", resolve_link)
    return calls


def test_resolution_accepts_anonymous_and_authenticated_people_without_setting_a_cookie(feature_client, http_calls):
    for headers in ({}, HEADERS, {**HEADERS, "Cookie": f"{COOKIE_NAME}=existing"}):
        response = feature_client.post(PATH, json={"invitation": TOKEN}, headers=headers)
        assert response.status_code == 200
        assert response.json() == {
            "survey": {"id": 2, "title": "Study"},
            "published_version": {"version_id": 4, "content": {"title": "Study", "sections": []}},
            "access": response.json()["access"],
        }
        assert response.headers["cache-control"] == "no-store"
        assert "set-cookie" not in response.headers
    assert http_calls == [(None, TOKEN, None), (USER, TOKEN, None), (USER, TOKEN, "existing")]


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
        (errors.LinkAssignmentRequiredError, 422),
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


# ---- Service ----


@pytest.fixture
def fresh(monkeypatch, survey_key_cache):
    """Resets the repository's entry and returns it, with ``resolve`` to resolve its link."""
    current = SimpleNamespace(data=entry())

    async def get_entry(session, user_id, link_id, token_hash):
        data = current.data
        if data.missing:
            return None
        recognition = data.recognition
        return SimpleNamespace(
            SurveyLink=data.SurveyLink,
            Survey=data.Survey,
            SurveyVersion=data.SurveyVersion,
            SurveyKeyVersion=data.SurveyKeyVersion,
            content_json=data.content_json,
            assigned=getattr(data, "assigned", data.subject),
            target=data.subject,
            account_subject=data.previous,
            account_email=data.account_email,
            subject=recognition.subject if recognition is not None else None,
            canonical=recognition.canonical if recognition is not None else None,
            token_hash=recognition.token_hash if recognition is not None else None,
        )

    monkeypatch.setattr(repository, "get_entry", get_entry)

    def reset(link_type="general"):
        current.data = data = entry()
        if link_type != "general":
            data.SurveyLink.link_type, data.SurveyLink.assigned_subject_id = link_type, SUBJECT
        data.transaction = Transaction()
        return data

    def resolve(data, user_id=None, recognition_token=None):
        url = link_url(data.SurveyLink, "https://example.test/respond", SurveyIntro("Study", None), SERVICE.invitations)
        invitation = url.split("#invitation=", 1)[1].split("&", 1)[0]
        return asyncio.run(SERVICE.resolve_link(session(data.transaction), user_id, survey_key_cache, invitation, recognition_token))

    def plan(data, user_id=USER, recognition_token=None):
        return SERVICE.access.verify(resolve(data, user_id, recognition_token).access.token).identity

    return SimpleNamespace(reset=reset, resolve=resolve, plan=plan, cache=survey_key_cache)


def test_allowed_links_return_the_published_document_and_access(fresh):
    for link_type, visibility, user_id in [
        ("general", "public", None),
        ("general", "link_only", USER),
        ("private", "private", None),
        ("authenticated", "private", USER),
    ]:
        data = fresh.reset(link_type)
        data.Survey.visibility = visibility
        result = fresh.resolve(data, user_id)
        assert result.published_version.version_id == 4 and result.survey.title == "Study"
        claims = SERVICE.access.verify(result.access.token)
        assert claims.single_use == (claims.subject_id == SUBJECT) == (link_type != "general")
        expected = CreateSubject if link_type == "general" else BindSubject if link_type == "authenticated" else ReuseSubject
        assert type(claims.identity.operation) is expected
        assert claims.identity.recognition is not None and data.transaction.outcome == "committed"
        assert data.SurveyLink.used_at is None


def test_access_carries_definitions_and_the_cached_public_keys_digest(fresh):
    data = fresh.reset()
    claims = SERVICE.access.verify(fresh.resolve(data).access.token)
    assert claims.answer_definitions == "compiled-definitions"
    assert (claims.survey_id, claims.key_version) == (2, 1)
    keys = fresh.cache.get(2, 1, expected_digest=decode_base64url(claims.public_keys_digest))
    assert keys == (1, b"E" * 1216, b"L" * 1216)


def test_resolution_refuses_invalid_access_state(fresh):
    cases = [
        ("SurveyLink", "is_active", False, errors.LinkInactiveError),
        ("SurveyVersion", "status", "draft", errors.SurveyNotPublishedError),
        ("SurveyVersion", "status", "archived", errors.SurveyNotPublishedError),
        ("SurveyVersion", "deleted_at", NOW, errors.SurveyNotPublishedError),
        ("SurveyVersion", "answer_definitions", None, UnsupportedDefinitionError),
        ("Survey", "visibility", "private", errors.PrivateSurveyGeneralLinkError),
        ("Survey", "default_response_store_id", None, errors.SurveyNoResponseStoreError),
        (None, "content_json", None, errors.SurveyNotPublishedError),
        (None, "SurveyVersion", None, errors.SurveyNotPublishedError),
        (None, "SurveyKeyVersion", None, SubmissionUnavailable),
        (None, "missing", True, errors.LinkNotFoundError),
    ]
    for target, field, value, error in cases:
        data = fresh.reset()
        setattr(getattr(data, target) if target else data, field, value)
        with pytest.raises(error):
            fresh.resolve(data)
        assert data.transaction.outcome == "rolled back", (field, value)


def test_only_assigned_links_are_single_use(fresh):
    data = fresh.reset()
    data.SurveyLink.used_at = NOW
    assert fresh.resolve(data).survey.id == 2
    for link_type in ("private", "authenticated"):
        data = fresh.reset(link_type)
        data.SurveyLink.used_at = NOW
        with pytest.raises(errors.LinkAlreadyUsedError):
            fresh.resolve(data, USER)


def test_resolution_plans_account_binding_without_writing(fresh):
    data = fresh.reset("authenticated")
    plan = fresh.plan(data)
    assert plan.operation == BindSubject(user_id=USER) and plan.recognition == RotateRecognition()
    assert data.subject.user_id is None and data.SurveyLink.used_at is None
    with pytest.raises(errors.LinkAuthRequiredError):
        fresh.resolve(fresh.reset("authenticated"), None)


def test_authenticated_assignment_ownership_and_email_rules(fresh):
    for assigned_owner in (None, USER, OTHER):
        for target_owner in (None, USER, OTHER):
            for email in (None, "wrong@x.io", "ANN@x.io"):
                data = fresh.reset("authenticated")
                data.assigned = SimpleNamespace(user_id=assigned_owner, contact_email=email)
                data.subject.user_id = target_owner
                case = (assigned_owner, target_owner, email)
                if OTHER in (assigned_owner, target_owner):
                    with pytest.raises(errors.LinkAccountMismatchError):
                        fresh.plan(data)
                elif assigned_owner is None and target_owner is None and email != "ANN@x.io":
                    with pytest.raises(errors.LinkEmailRequiredError if email is None else errors.LinkEmailMismatchError):
                        fresh.plan(data)
                    assert data.transaction.outcome == "rolled back", case
                else:
                    plan = fresh.plan(data)
                    assert type(plan.operation) is (BindSubject if target_owner is None else ReuseSubject), case


def test_account_transfer_applies_only_to_authenticated_assignments(fresh):
    data = fresh.reset("authenticated")
    data.previous = SimpleNamespace(id=PREVIOUS)
    plan = fresh.plan(data)
    assert plan.operation == BindSubject(user_id=USER, transfer_from=PREVIOUS) and plan.merge_sources == (PREVIOUS,)

    data = fresh.reset("private")
    data.previous = SimpleNamespace(id=PREVIOUS)
    plan = fresh.plan(data)
    assert plan.operation == ReuseSubject(user_id=USER, expected_owner=None) and not plan.merge_sources

    data = fresh.reset("authenticated")
    data.subject.user_id, data.subject.contact_email = USER, None
    assert fresh.plan(data).operation == ReuseSubject(user_id=USER, expected_owner=USER)

    data = fresh.reset("authenticated")
    data.assigned = SimpleNamespace(user_id=None, contact_email="ann@x.io", canonical_subject_id=SUBJECT)
    assert fresh.plan(data).operation == BindSubject(user_id=USER)


def test_recognition_keeps_or_rotates_with_safe_subject_merging(fresh):
    for kind in ["matching", "alias", "anonymous", "another_account", "invalid"]:
        data = fresh.reset("authenticated")
        data.subject.user_id = USER
        source_id = SUBJECT if kind == "matching" else SubjectId(UUID(int=31))
        source = SimpleNamespace(id=source_id, user_id=OTHER if kind == "another_account" else None)
        if kind != "invalid":
            data.recognition = SimpleNamespace(subject=source, canonical=data.subject if kind == "alias" else None, token_hash="old-hash")
        plan = fresh.plan(data, USER, "old-token")
        if kind == "matching":
            assert plan.recognition is None
        else:
            assert plan.recognition == RotateRecognition(revoke_token_hash=None if kind == "invalid" else "old-hash"), kind
        assert plan.merge_sources == ((source_id,) if kind == "anonymous" else ()), kind


def test_invalid_canonical_assignments_are_refused(fresh):
    for case, error in [
        ("missing_target", errors.LinkAssignmentRequiredError),
        ("missing_assigned", errors.LinkAssignmentRequiredError),
        ("other_account", errors.LinkAccountMismatchError),
    ]:
        data = fresh.reset("authenticated")
        if case == "missing_target":
            data.assigned, data.subject = data.subject, None
        elif case == "missing_assigned":
            data.assigned = None
        else:
            data.subject.user_id = USER
            data.assigned = SimpleNamespace(user_id=OTHER)
        with pytest.raises(error):
            fresh.resolve(data, USER)
        assert data.transaction.outcome == "rolled back", case
