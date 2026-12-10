"""Respondent link HTTP contracts and access/account/recognition workflows.

Repositories are faked; database integration remains deferred.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from types import SimpleNamespace
from typing import cast
from uuid import UUID

import pytest
from pydantic import SecretStr

from app.capabilities.survey_access.tokens import SurveyAccess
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
from app.models.schema.responses import from_row, stored_document
from app.models.schema.types import SubjectId, UserId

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
    link = SimpleNamespace(
        id=UUID(int=1),
        project_id=1,
        survey_id=2,
        token=TOKEN,
        name="Invitation",
        is_active=True,
        link_type="general",
        assignment_source="manual",
        assigned_subject_id=None,
        expires_at=None,
        used_at=None,
        emailed_at=None,
        created_at=NOW,
    )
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
    version = SimpleNamespace(id=4, status="published", deleted_at=None)
    # The published document as Postgres returns jsonb text: read without the parsed column.
    return SimpleNamespace(SurveyLink=link, Survey=survey, SurveyVersion=version, content_json=STORED_DOCUMENT, assigned_user_id=None)


def resolved(data):
    return ResolvedSurveyResponse(
        survey=from_row(RespondentSurvey, data.Survey),
        published_version=PublishedVersion(version_id=data.SurveyVersion.id, content=stored_document(data.content_json)),
        access=SurveyAccessToken(token="issued-access", expires_at=NOW + timedelta(seconds=300)),
    )


@pytest.fixture
def http_calls(monkeypatch, data):
    calls: list[tuple] = []

    async def resolve_link(self, session, user_id, invitation, recognition_token):
        calls.append(("resolve", user_id, invitation, recognition_token))
        return resolved(data), None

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


@pytest.mark.parametrize(
    "payload", [{}, {"invitation": ""}, {"invitation": " "}, {"invitation": "x" * 2049}, {"invitation": TOKEN, "user_id": str(OTHER)}]
)
def test_requests_are_validated_before_the_service(feature_client, http_calls, payload):
    assert feature_client.post(PATH, json=payload, headers=HEADERS).status_code == 400
    assert http_calls == []


def test_resolution_sets_a_secure_scoped_cookie(feature_client, http_calls, monkeypatch, data):
    async def resolve_link(self, session, user_id, invitation, recognition_token):
        http_calls.append(("resolve", user_id, invitation, recognition_token))
        return resolved(data), "new-recognition"

    monkeypatch.setattr(service.RespondentLinkService, "resolve_link", resolve_link)
    response = feature_client.post(PATH, json={"invitation": TOKEN}, headers={**HEADERS, "Cookie": f"{COOKIE_NAME}=existing"})
    assert response.status_code == 200
    assert http_calls == [("resolve", USER, TOKEN, "existing")]
    cookie = response.headers["set-cookie"]
    for attribute in (f"{COOKIE_NAME}=new-recognition", "HttpOnly", "Secure", "SameSite=lax", "Path=/respondent", "Max-Age=31536000"):
        assert attribute in cookie
    assert "recognition" not in response.json()


def test_a_matching_cookie_is_not_reissued(feature_client, http_calls, monkeypatch, data):
    async def resolve_link(*args):
        return resolved(data), None

    monkeypatch.setattr(service.RespondentLinkService, "resolve_link", resolve_link)
    response = feature_client.post(PATH, json={"invitation": TOKEN}, headers=HEADERS)
    assert response.status_code == 200 and "set-cookie" not in response.headers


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
def stored(monkeypatch, data):
    state = {
        "row": data,
        "data": data,
        "service": service.RespondentLinkService(SurveyInvitations(SECRET), SurveyAccess(SECRET)),
        "subject": SimpleNamespace(id=SUBJECT, project_id=1, user_id=None, contact_email="ann@x.io", canonical_subject_id=None),
        "previous": None,
        "recognition": None,
        "writes": cast(list[tuple], []),
        "account": SimpleNamespace(email="ANN@x.io"),
    }

    async def get_entry(session, user_id, project_id, survey_id, link_id, token_hash):
        if state["row"] is None:
            return None
        recognition = state["recognition"]
        return SimpleNamespace(
            SurveyLink=state["row"].SurveyLink,
            Survey=state["row"].Survey,
            SurveyVersion=state["row"].SurveyVersion,
            content_json=state["row"].content_json,
            assigned=state.get("assigned", state["subject"]),
            target=state["subject"],
            account_subject=state["previous"],
            account_email=state["account"].email if state["account"] is not None else None,
            subject=recognition.subject if recognition is not None else None,
            canonical=recognition.canonical if recognition is not None else None,
            token_hash=recognition.token_hash if recognition is not None else None,
        )

    async def create_recognized_subject(session, user_id, project_id, code, token_hash, expires_at):
        state["writes"].append(("create", user_id, token_hash, expires_at))
        return state["subject"]

    async def attach_account(session, user_id, subject_id):
        state["writes"].append(("attach", user_id, subject_id))
        state["subject"].user_id = user_id

    async def release_account(session, subject_id):
        state["writes"].append(("release", subject_id))

    async def merge_subject(session, project_id, source_id, target_id):
        state["writes"].append(("merge", source_id, target_id))

    async def get_recognition(session, project_id, token_hash):
        return state["recognition"]

    async def revoke_recognition(session, token_hash):
        state["writes"].append(("revoke", token_hash))

    async def insert_recognition(session, subject_id, token_hash, expires_at):
        state["writes"].append(("issue", subject_id, token_hash, expires_at))

    for fn in (
        get_entry,
        create_recognized_subject,
        attach_account,
        release_account,
        merge_subject,
        get_recognition,
        revoke_recognition,
        insert_recognition,
    ):
        monkeypatch.setattr(repository, fn.__name__, fn)
    return state


def run(coroutine):
    return asyncio.run(coroutine)


def resolve(stored, transaction, user_id=None, recognition_token=None):
    url = link_url(stored["data"].SurveyLink, "https://example.test/respond", SurveyIntro("Study", None), stored["service"].invitations)
    invitation = url.split("#invitation=", 1)[1].split("&", 1)[0]
    return run(stored["service"].resolve_link(transaction, user_id, invitation, recognition_token))


@pytest.mark.parametrize(
    "link_type,visibility,user_id",
    [("general", "public", None), ("general", "link_only", USER), ("private", "private", None), ("authenticated", "private", USER)],
)
def test_allowed_links_return_the_published_document_and_access(stored, data, transaction, link_type, visibility, user_id):
    data.SurveyLink.link_type = link_type
    data.SurveyLink.assigned_subject_id = SUBJECT if link_type != "general" else None
    data.Survey.visibility = visibility
    data.assigned_user_id = USER if link_type == "authenticated" else None
    result, recognition = resolve(stored, transaction, user_id)
    assert result.published_version.version_id == 4 and result.survey.title == "Study"
    claims = stored["service"].access.verify(result.access.token)
    assert claims.subject_id == SUBJECT and claims.single_use == (link_type != "general")
    assert recognition is not None and transaction.outcome == "committed"
    assert data.SurveyLink.used_at is None


@pytest.mark.parametrize(
    "target,field,value,error",
    [
        ("SurveyLink", "is_active", False, errors.LinkInactiveError),
        ("SurveyLink", "expires_at", NOW - timedelta(seconds=1), errors.LinkExpiredError),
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
        assert resolve(stored, transaction)[0].survey.id == 2


@pytest.fixture
def assigned(stored, data):
    data.SurveyLink.link_type, data.SurveyLink.assigned_subject_id = "authenticated", SUBJECT
    return stored


def test_resolution_binds_account_and_only_stores_a_recognition_hash(assigned, transaction):
    link, token = resolve(assigned, transaction, USER)
    assert link.survey.id == assigned["row"].Survey.id and transaction.outcome == "committed"
    assert assigned["writes"][0] == ("attach", USER, SUBJECT)
    issued = assigned["writes"][1]
    assert issued[:3] == ("issue", SUBJECT, sha256(token.encode()).hexdigest())
    assert issued[3] > datetime.now(UTC) + timedelta(days=364)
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
    resolve(assigned, transaction, USER)
    assert assigned["writes"][:3] == [("release", previous_id), ("merge", previous_id, SUBJECT), ("attach", USER, SUBJECT)]


def test_already_bound_accounts_do_not_need_the_old_contact_email(assigned, transaction):
    assigned["subject"].user_id, assigned["subject"].contact_email = USER, None
    resolve(assigned, transaction, USER)
    assert [write[0] for write in assigned["writes"]] == ["issue"]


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
    _, token = resolve(assigned, transaction, USER, "old-token")
    if kind == "matching":
        assert token is None and assigned["writes"] == []
    else:
        assert token is not None
        assert [write[0] for write in assigned["writes"]] == {
            "alias": ["revoke", "issue"],
            "anonymous": ["merge", "revoke", "issue"],
            "another_account": ["revoke", "issue"],
            "invalid": ["issue"],
        }[kind]


def test_a_token_write_failure_rolls_the_whole_resolution_back(assigned, transaction, monkeypatch):
    async def fail(*args):
        raise RuntimeError("database failure")

    monkeypatch.setattr(repository, "insert_recognition", fail)
    with pytest.raises(RuntimeError, match="database failure"):
        resolve(assigned, transaction, USER)
    assert transaction.outcome == "rolled back"


def test_canonical_alias_binding_preserves_the_original_email_check(assigned, transaction):
    alias = SimpleNamespace(user_id=None, contact_email="ann@x.io", canonical_subject_id=SUBJECT)
    assigned["assigned"] = alias
    resolve(assigned, transaction, USER)
    assert assigned["writes"][0] == ("attach", USER, SUBJECT)
    assert transaction.outcome == "committed"


@pytest.mark.parametrize(
    "case,error",
    [
        ("missing", errors.LinkAssignmentRequiredError),
        ("chain", errors.SubjectResolutionError),
        ("other_account", errors.LinkAccountMismatchError),
    ],
)
def test_invalid_canonical_assignments_do_not_write(assigned, transaction, case, error):
    if case == "missing":
        assigned["subject"] = None
    elif case == "chain":
        assigned["subject"].canonical_subject_id = SubjectId(UUID(int=99))
    else:
        assigned["subject"].user_id = USER
        assigned["assigned"] = SimpleNamespace(user_id=OTHER)
    with pytest.raises(error):
        resolve(assigned, transaction, USER)
    assert assigned["writes"] == [] and transaction.outcome == "rolled back"
