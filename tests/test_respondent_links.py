"""Respondent link HTTP contracts and access/account/recognition workflows.

Repositories are faked; database integration remains deferred.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import cast
from uuid import UUID

import pytest
from pydantic import SecretStr

from app.capabilities.encryption.errors import SubmissionUnavailable, UnsupportedDefinitionError
from app.capabilities.survey_access.tokens import BindSubject, CreateSubject, ReuseSubject, RotateRecognition, SurveyAccess
from app.capabilities.survey_invitations.tokens import SurveyInvitations
from app.capabilities.survey_invitations.welcome import SurveyIntro
from app.features.respondent import errors
from app.features.respondent.repositories import resolution as repository
from app.features.respondent.schemas import (
    PublishedVersion,
    ResolvedSurveyResponse,
    RespondentSurvey,
    SurveyAccessToken,
)
from app.features.respondent.services import resolution as service
from app.features.respondent.services.identity import COOKIE_NAME
from app.features.surveys.services.links import link_url
from app.helpers import decode_base64url
from app.models.orm import SurveyLink
from app.models.schema.responses import from_row, stored_document
from app.models.schema.types import ProjectId, SubjectId, SurveyId, SurveyLinkId, UserId

USER = UserId(UUID(int=11))
OTHER = UserId(UUID(int=12))
SUBJECT = SubjectId(UUID(int=21))
NOW = datetime.now(UTC)
STORED_DOCUMENT = '{"title": "Study", "sections": []}'
PATH = "/respondent/links/resolve"
HEADERS = {"Authorization": f"Bearer {USER}"}
TOKEN = "a.b.c"
SECRET = SecretStr("s" * 32)


@pytest.fixture
def data():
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
        SurveyLink=link, Survey=survey, SurveyVersion=version, SurveyKeyVersion=key, content_json=STORED_DOCUMENT, assigned_user_id=None
    )


def resolved(data):
    return ResolvedSurveyResponse(
        survey=from_row(RespondentSurvey, data.Survey),
        published_version=PublishedVersion(version_id=data.SurveyVersion.id, content=stored_document(data.content_json)),
        access=SurveyAccessToken(token="issued-access", expires_at=NOW + timedelta(seconds=300)),
    )


@pytest.fixture
def http_calls(monkeypatch, data):
    calls: list[tuple] = []

    async def resolve_link(self, session, user_id, cache, invitation, recognition_token):
        calls.append(("resolve", user_id, invitation, recognition_token))
        return resolved(data)

    monkeypatch.setattr(service.RespondentLinkService, "resolve_link", resolve_link)
    return calls


@pytest.mark.parametrize("headers,user_id", [({}, None), (HEADERS, USER)])
def test_resolution_accepts_anonymous_and_authenticated_people(feature_client, http_calls, headers, user_id):
    response = feature_client.post(PATH, json={"invitation": TOKEN}, headers=headers)
    assert response.status_code == 200
    assert http_calls == [("resolve", user_id, TOKEN, None)]
    payload = response.json()
    assert payload["survey"]["title"] == "Study"
    assert payload["published_version"] == {"version_id": 4, "content": {"title": "Study", "sections": []}}
    assert payload.keys() == {"survey", "published_version", "access"}
    assert payload["survey"] == {"id": 2, "title": "Study"}
    assert response.headers["cache-control"] == "no-store"
    assert "set-cookie" not in response.headers


@pytest.mark.parametrize("authorization,status", [("Bearer machine", 403), ("Basic credentials", 401), ("Bearer invalid", 401), ("", 401)])
def test_optional_auth_does_not_downgrade_supplied_bad_credentials(feature_client, http_calls, authorization, status):
    response = feature_client.post(PATH, json={"invitation": TOKEN}, headers={"Authorization": authorization})
    assert response.status_code == status and http_calls == []


@pytest.mark.parametrize("payload", [{}, {"invitation": TOKEN, "user_id": str(OTHER)}])
def test_requests_are_validated_before_the_service(feature_client, http_calls, payload):
    assert feature_client.post(PATH, json=payload, headers=HEADERS).status_code == 400
    assert http_calls == []


def test_resolution_never_sets_a_recognition_cookie(feature_client, http_calls):
    response = feature_client.post(PATH, json={"invitation": TOKEN}, headers={**HEADERS, "Cookie": f"{COOKIE_NAME}=existing"})
    assert response.status_code == 200 and "set-cookie" not in response.headers
    assert http_calls == [("resolve", USER, TOKEN, "existing")]


@pytest.mark.parametrize(
    "error,status",
    [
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
    ],
)
def test_access_failures_use_problem_responses(feature_client, http_calls, monkeypatch, error, status):
    async def fail(*args):
        raise error

    monkeypatch.setattr(service.RespondentLinkService, "resolve_link", fail)
    response = feature_client.post(PATH, json={"invitation": TOKEN})
    assert response.status_code == status
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["detail"] == error.detail


@pytest.fixture
def stored(monkeypatch, data, survey_key_cache):
    state = {
        "cache": survey_key_cache,
        "row": data,
        "data": data,
        "service": service.RespondentLinkService(SurveyInvitations(SECRET), SurveyAccess(SECRET)),
        "subject": SimpleNamespace(
            id=SUBJECT, project_id=1, user_id=None, contact_email="ann@x.io", canonical_subject_id=None, subject_code="subject"
        ),
        "previous": None,
        "recognition": None,
        "writes": cast(list[tuple], []),
        "account": SimpleNamespace(email="ANN@x.io"),
    }

    async def get_entry(session, user_id, link_id, token_hash):
        if state["row"] is None:
            return None
        recognition = state["recognition"]
        return SimpleNamespace(
            SurveyLink=state["row"].SurveyLink,
            Survey=state["row"].Survey,
            SurveyVersion=state["row"].SurveyVersion,
            SurveyKeyVersion=state["row"].SurveyKeyVersion,
            content_json=state["row"].content_json,
            assigned=state.get("assigned", state["subject"]),
            target=state["subject"],
            account_subject=state["previous"],
            account_email=state["account"].email if state["account"] is not None else None,
            subject=recognition.subject if recognition is not None else None,
            canonical=recognition.canonical if recognition is not None else None,
            token_hash=recognition.token_hash if recognition is not None else None,
        )

    monkeypatch.setattr(repository, "get_entry", get_entry)
    return state


def run(coroutine):
    return asyncio.run(coroutine)


def resolve(stored, transaction, user_id=None, recognition_token=None):
    url = link_url(stored["data"].SurveyLink, "https://example.test/respond", SurveyIntro("Study", None), stored["service"].invitations)
    invitation = url.split("#invitation=", 1)[1].split("&", 1)[0]
    return run(stored["service"].resolve_link(transaction, user_id, stored["cache"], invitation, recognition_token))


@pytest.mark.parametrize(
    "link_type,visibility,user_id",
    [("general", "public", None), ("general", "link_only", USER), ("private", "private", None), ("authenticated", "private", USER)],
)
def test_allowed_links_return_the_published_document_and_access(stored, data, transaction, link_type, visibility, user_id):
    data.SurveyLink.link_type = link_type
    data.SurveyLink.assigned_subject_id = SUBJECT if link_type != "general" else None
    data.Survey.visibility = visibility
    data.assigned_user_id = USER if link_type == "authenticated" else None
    result = resolve(stored, transaction, user_id)
    assert result.published_version.version_id == 4 and result.survey.title == "Study"
    claims = stored["service"].access.verify(result.access.token)
    assert claims.single_use == (link_type != "general")
    assert (claims.subject_id == SUBJECT) == (link_type != "general")
    expected = CreateSubject if link_type == "general" else BindSubject if link_type == "authenticated" else ReuseSubject
    assert type(claims.identity.operation) is expected
    assert claims.identity.recognition is not None and transaction.outcome == "committed"
    assert data.SurveyLink.used_at is None


def test_access_carries_definitions_and_the_cached_public_keys_digest(stored, data, transaction):
    result = resolve(stored, transaction)
    claims = stored["service"].access.verify(result.access.token)
    assert claims.answer_definitions == "compiled-definitions" and claims.key_version == 1
    keys = stored["cache"].get(claims.survey_id, claims.key_version, expected_digest=decode_base64url(claims.public_keys_digest))
    key = data.SurveyKeyVersion
    assert keys == (key.protocol_version, key.public_key, key.linkage_public_key)
    assert (claims.survey_id, claims.key_version) == (2, 1)


@pytest.mark.parametrize(
    "target,field,error",
    [("SurveyVersion", "answer_definitions", UnsupportedDefinitionError), ("", "SurveyKeyVersion", SubmissionUnavailable)],
)
def test_resolution_refuses_a_version_that_cannot_be_submitted(stored, data, transaction, target, field, error):
    setattr(getattr(data, target) if target else data, field, None)
    with pytest.raises(error):
        resolve(stored, transaction)
    assert transaction.outcome == "rolled back"


@pytest.mark.parametrize(
    "target,field,value,error",
    [
        ("SurveyLink", "is_active", False, errors.LinkInactiveError),
        ("SurveyVersion", "status", "draft", errors.SurveyNotPublishedError),
        ("SurveyVersion", "status", "archived", errors.SurveyNotPublishedError),
        ("", "content_json", None, errors.SurveyNotPublishedError),
        ("SurveyVersion", "deleted_at", NOW, errors.SurveyNotPublishedError),
        ("Survey", "visibility", "private", errors.PrivateSurveyGeneralLinkError),
        ("Survey", "default_response_store_id", None, errors.SurveyNoResponseStoreError),
    ],
)
def test_resolution_refuses_invalid_access_state(stored, data, transaction, target, field, value, error):
    setattr(getattr(data, target) if target else data, field, value)
    with pytest.raises(error):
        resolve(stored, transaction)
    assert stored["writes"] == []


@pytest.mark.parametrize(
    "user_id,assigned,error",
    [(None, USER, errors.LinkAuthRequiredError), (USER, OTHER, errors.LinkAccountMismatchError)],
)
def test_authenticated_links_require_the_assigned_account(stored, data, transaction, user_id, assigned, error):
    data.SurveyLink.link_type, data.SurveyLink.assigned_subject_id, data.assigned_user_id = "authenticated", SUBJECT, assigned
    stored["subject"].user_id = assigned
    with pytest.raises(error):
        resolve(stored, transaction, user_id)


@pytest.mark.parametrize("missing", ["link", "version"])
def test_missing_link_or_published_version_is_not_found(stored, data, transaction, missing):
    if missing == "link":
        stored["row"] = None
    else:
        data.SurveyVersion = None
    with pytest.raises(errors.LinkNotFoundError if missing == "link" else errors.SurveyNotPublishedError):
        resolve(stored, transaction)


@pytest.mark.parametrize(
    "link_type,error", [("general", None), ("private", errors.LinkAlreadyUsedError), ("authenticated", errors.LinkAlreadyUsedError)]
)
def test_only_assigned_links_are_single_use(stored, data, transaction, link_type, error):
    data.SurveyLink.link_type = link_type
    data.SurveyLink.assigned_subject_id = SUBJECT if link_type != "general" else None
    data.SurveyLink.used_at = NOW
    if error:
        with pytest.raises(error):
            resolve(stored, transaction, USER)
    else:
        assert resolve(stored, transaction).survey.id == 2


@pytest.fixture
def assigned(stored, data):
    data.SurveyLink.link_type, data.SurveyLink.assigned_subject_id = "authenticated", SUBJECT
    return stored


def planned(stored, transaction, user_id=USER, recognition_token=None):
    result = resolve(stored, transaction, user_id, recognition_token)
    assert stored["writes"] == []
    return stored["service"].access.verify(result.access.token).identity


def test_resolution_plans_account_binding_and_browser_recognition_without_writing(assigned, transaction):
    plan = planned(assigned, transaction)
    assert plan.operation == BindSubject(user_id=USER)
    assert plan.recognition == RotateRecognition()
    assert assigned["subject"].user_id is None
    assert assigned["row"].SurveyLink.used_at is None


@pytest.mark.parametrize(
    "field,value,error",
    [
        ("contact_email", None, errors.LinkEmailRequiredError),
        ("contact_email", "other@x.io", errors.LinkEmailMismatchError),
        ("user_id", OTHER, errors.LinkAccountMismatchError),
    ],
)
def test_wrong_account_cannot_bind_an_assigned_subject(assigned, transaction, field, value, error):
    setattr(assigned["subject"], field, value)
    with pytest.raises(error):
        resolve(assigned, transaction, USER)
    assert assigned["writes"] == [] and transaction.outcome == "rolled back"


def test_an_existing_account_subject_releases_its_account_and_merges_before_binding(assigned, transaction):
    previous_id = SubjectId(UUID(int=30))
    assigned["previous"] = SimpleNamespace(id=previous_id)
    plan = planned(assigned, transaction)
    assert plan.operation == BindSubject(user_id=USER, transfer_from=previous_id) and plan.merge_sources == (previous_id,)


def test_already_bound_accounts_do_not_need_the_old_contact_email(assigned, transaction):
    assigned["subject"].user_id, assigned["subject"].contact_email = USER, None
    plan = planned(assigned, transaction)
    assert plan.operation == ReuseSubject(user_id=USER, expected_owner=USER) and plan.recognition is not None


@pytest.mark.parametrize("assigned_owner", [None, USER, OTHER])
@pytest.mark.parametrize("target_owner", [None, USER, OTHER])
@pytest.mark.parametrize("email", [None, "wrong@x.io", "ANN@x.io"])
def test_authenticated_assignment_ownership_and_email_rules(assigned, transaction, assigned_owner, target_owner, email):
    assigned["assigned"] = SimpleNamespace(user_id=assigned_owner, contact_email=email)
    assigned["subject"].user_id = target_owner
    if OTHER in (assigned_owner, target_owner):
        with pytest.raises(errors.LinkAccountMismatchError):
            planned(assigned, transaction)
    elif assigned_owner is None and target_owner is None and email != "ANN@x.io":
        with pytest.raises(errors.LinkEmailRequiredError if email is None else errors.LinkEmailMismatchError):
            planned(assigned, transaction)
    else:
        plan = planned(assigned, transaction)
        assert type(plan.operation) is (BindSubject if target_owner is None else ReuseSubject)
    assert assigned["writes"] == []


def test_a_private_assignment_does_not_bind_or_transfer_the_callers_account(assigned, transaction):
    assigned["data"].SurveyLink.link_type = "private"
    assigned["previous"] = SimpleNamespace(id=SubjectId(UUID(int=30)))
    plan = planned(assigned, transaction)
    assert plan.operation == ReuseSubject(user_id=USER, expected_owner=None) and not plan.merge_sources


@pytest.mark.parametrize("kind", ["matching", "alias", "anonymous", "another_account", "invalid"])
def test_recognition_keeps_or_rotates_with_safe_subject_merging(assigned, transaction, kind):
    subject = assigned["subject"]
    subject.user_id = USER
    source_id = SUBJECT if kind == "matching" else SubjectId(UUID(int=31))
    source = SimpleNamespace(id=source_id, user_id=OTHER if kind == "another_account" else None)
    assigned["recognition"] = (
        None
        if kind == "invalid"
        else SimpleNamespace(
            subject=source,
            canonical=subject if kind == "alias" else None,
            token_hash="old-hash",
        )
    )
    plan = planned(assigned, transaction, USER, "old-token")
    if kind == "matching":
        assert plan.recognition is None
    else:
        assert plan.recognition == RotateRecognition(revoke_token_hash=None if kind == "invalid" else "old-hash")
    assert plan.merge_sources == ((source_id,) if kind == "anonymous" else ())


def test_canonical_alias_binding_preserves_the_original_email_check(assigned, transaction):
    alias = SimpleNamespace(user_id=None, contact_email="ann@x.io", canonical_subject_id=SUBJECT)
    assigned["assigned"] = alias
    assert planned(assigned, transaction).operation == BindSubject(user_id=USER)
    assert transaction.outcome == "committed"


@pytest.mark.parametrize(
    "case,error",
    [
        ("missing_target", errors.LinkAssignmentRequiredError),
        ("missing_assigned", errors.LinkAssignmentRequiredError),
        ("other_account", errors.LinkAccountMismatchError),
    ],
)
def test_invalid_canonical_assignments_do_not_write(assigned, transaction, case, error):
    if case == "missing_target":
        assigned["subject"] = None
    elif case == "missing_assigned":
        assigned["assigned"] = None
    else:
        assigned["subject"].user_id = USER
        assigned["assigned"] = SimpleNamespace(user_id=OTHER)
    with pytest.raises(error):
        resolve(assigned, transaction, USER)
    assert assigned["writes"] == [] and transaction.outcome == "rolled back"
