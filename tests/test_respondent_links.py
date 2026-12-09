"""Respondent link HTTP contracts and access/account/recognition workflows.

Repositories are faked; database integration remains deferred.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from types import SimpleNamespace
from uuid import UUID

import pytest

from app.capabilities.respondents import repository
from app.capabilities.respondents.service import COOKIE_NAME
from app.features.respondent_links import errors, service
from app.features.respondent_links.schemas import LinkRead, PublishedVersionRead, ResolvedLink, SurveyRead
from app.models.schema.survey_document import SurveyContent
from app.models.schema.types import SubjectId, UserId

USER = UserId(UUID(int=11))
OTHER = UserId(UUID(int=12))
SUBJECT = SubjectId(UUID(int=21))
NOW = datetime.now(UTC)
PATH = "/respondent/links/resolve"
VERIFY = "/respondent/links/verification/link"
HEADERS = {"Authorization": f"Bearer {USER}"}
TOKEN = "A" * 43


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
    version = SimpleNamespace(id=4, status="published", deleted_at=None, content=SurveyContent(title="Study", sections=[]))
    return SimpleNamespace(SurveyLink=link, Survey=survey, SurveyVersion=version, assigned_user_id=None)


def resolved(data):
    return ResolvedLink(
        link=LinkRead.model_validate(data.SurveyLink),
        survey=SurveyRead.model_validate(data.Survey),
        published_version=PublishedVersionRead.model_validate(data.SurveyVersion),
    )


@pytest.fixture
def http_calls(monkeypatch, data):
    calls: list[tuple] = []

    async def resolve_link(session, user_id, token):
        calls.append(("resolve", user_id, token))
        return resolved(data)

    async def verify_link(session, user_id, token, recognition_token):
        calls.append(("verify", user_id, token, recognition_token))
        return LinkRead.model_validate(data.SurveyLink), "new-recognition"

    monkeypatch.setattr(service, "resolve_link", resolve_link)
    monkeypatch.setattr(service, "verify_link", verify_link)
    return calls


@pytest.mark.parametrize("headers,user_id", [({}, None), (HEADERS, USER)])
def test_resolution_accepts_anonymous_and_authenticated_people(feature_client, http_calls, headers, user_id):
    response = feature_client.post(PATH, json={"token": TOKEN}, headers=headers)
    assert response.status_code == 200
    assert http_calls == [("resolve", user_id, TOKEN)]
    payload = response.json()
    assert payload["survey"]["title"] == "Study"
    assert payload["published_version"] == {"version_id": 4, "content": {"title": "Study", "sections": []}}
    assert "token" not in payload["link"] and "assigned_subject_email" not in payload["link"]
    assert response.headers["cache-control"] == "no-store"
    assert "set-cookie" not in response.headers


@pytest.mark.parametrize("authorization,status", [("Bearer machine", 403), ("Basic credentials", 401), ("Bearer invalid", 401), ("", 401)])
def test_optional_auth_does_not_downgrade_supplied_bad_credentials(feature_client, http_calls, authorization, status):
    response = feature_client.post(PATH, json={"token": TOKEN}, headers={"Authorization": authorization})
    assert response.status_code == status and http_calls == []


@pytest.mark.parametrize("path", [PATH, VERIFY])
@pytest.mark.parametrize("payload", [{}, {"token": ""}, {"token": " "}, {"token": "x" * 513}, {"token": TOKEN, "user_id": str(OTHER)}])
def test_requests_are_validated_before_the_service(feature_client, http_calls, path, payload):
    assert feature_client.post(path, json=payload, headers=HEADERS).status_code == 400
    assert http_calls == []


@pytest.mark.parametrize("authorization,status", [(None, 401), ("Bearer machine", 403)])
def test_verification_requires_a_person(feature_client, http_calls, authorization, status):
    headers = {"Authorization": authorization} if authorization is not None else {}
    assert feature_client.post(VERIFY, json={"token": TOKEN}, headers=headers).status_code == status
    assert http_calls == []


def test_verification_sets_a_secure_scoped_cookie(feature_client, http_calls):
    response = feature_client.post(VERIFY, json={"token": TOKEN}, headers={**HEADERS, "Cookie": f"{COOKIE_NAME}=existing"})
    assert response.status_code == 200
    assert http_calls == [("verify", USER, TOKEN, "existing")]
    cookie = response.headers["set-cookie"]
    for attribute in (f"{COOKIE_NAME}=new-recognition", "HttpOnly", "Secure", "SameSite=lax", "Path=/respondent", "Max-Age=31536000"):
        assert attribute in cookie
    assert "recognition" not in response.json()


def test_a_matching_cookie_is_not_reissued(feature_client, http_calls, monkeypatch, data):
    async def verify_link(*args):
        return LinkRead.model_validate(data.SurveyLink), None

    monkeypatch.setattr(service, "verify_link", verify_link)
    response = feature_client.post(VERIFY, json={"token": TOKEN}, headers=HEADERS)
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
        (errors.LinkVerificationRequiredError, 403),
        (errors.LinkEmailMismatchError, 403),
        (errors.LinkAssignmentRequiredError, 422),
        (errors.SurveyNotPublishedError, 404),
        (errors.SurveyNoResponseStoreError, 422),
    ],
)
def test_access_failures_use_problem_responses(feature_client, http_calls, monkeypatch, error, status):
    async def fail(*args):
        raise error

    monkeypatch.setattr(service, "resolve_link", fail)
    response = feature_client.post(PATH, json={"token": TOKEN})
    assert response.status_code == status
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["detail"] == error.detail


@pytest.fixture
def stored(monkeypatch, data):
    state = {
        "row": data,
        "subject": SimpleNamespace(id=SUBJECT, project_id=1, user_id=None, contact_email="ann@x.io", canonical_subject_id=None),
        "previous": None,
        "recognition": None,
        "writes": [],
        "account": SimpleNamespace(email="ANN@x.io"),
    }

    async def get_resolution(session, token):
        return state["row"]

    async def get_verification(session, user_id, token, token_hash):
        if state["row"] is None:
            return None
        recognition = state["recognition"]
        return SimpleNamespace(
            SurveyLink=state["row"].SurveyLink,
            assigned=state.get("assigned", state["subject"]),
            target=state["subject"],
            account_subject=state["previous"],
            account_email=state["account"].email if state["account"] is not None else None,
            subject=recognition.subject if recognition is not None else None,
            canonical=recognition.canonical if recognition is not None else None,
            token_hash=recognition.token_hash if recognition is not None else None,
        )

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
        get_resolution,
        get_verification,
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


@pytest.mark.parametrize(
    "link_type,visibility,user_id",
    [("general", "public", None), ("general", "link_only", USER), ("private", "private", None), ("authenticated", "private", USER)],
)
def test_allowed_links_return_the_published_document_without_writes(stored, data, link_type, visibility, user_id):
    data.SurveyLink.link_type = link_type
    data.SurveyLink.assigned_subject_id = SUBJECT if link_type != "general" else None
    data.Survey.visibility = visibility
    data.assigned_user_id = USER if link_type == "authenticated" else None
    result = run(service.resolve_link(None, user_id, TOKEN))  # type: ignore[arg-type]
    assert result.published_version.version_id == 4 and result.survey.title == "Study"
    assert stored["writes"] == []


@pytest.mark.parametrize(
    "target,field,value,error",
    [
        ("SurveyLink", "is_active", False, errors.LinkInactiveError),
        ("SurveyLink", "expires_at", NOW - timedelta(seconds=1), errors.LinkExpiredError),
        ("SurveyVersion", "status", "draft", errors.SurveyNotPublishedError),
        ("SurveyVersion", "status", "archived", errors.SurveyNotPublishedError),
        ("SurveyVersion", "content", None, errors.SurveyNotPublishedError),
        ("SurveyVersion", "deleted_at", NOW, errors.SurveyNotPublishedError),
        ("Survey", "visibility", "private", errors.PrivateSurveyGeneralLinkError),
        ("Survey", "default_response_store_id", None, errors.SurveyNoResponseStoreError),
    ],
)
def test_resolution_refuses_invalid_access_state(stored, data, target, field, value, error):
    setattr(getattr(data, target), field, value)
    with pytest.raises(error):
        run(service.resolve_link(None, None, TOKEN))  # type: ignore[arg-type]
    assert stored["writes"] == []


@pytest.mark.parametrize(
    "user_id,assigned,error",
    [(None, USER, errors.LinkAuthRequiredError), (USER, None, errors.LinkVerificationRequiredError), (USER, OTHER, errors.LinkAccountMismatchError)],
)
def test_authenticated_links_require_the_assigned_account(stored, data, user_id, assigned, error):
    data.SurveyLink.link_type, data.SurveyLink.assigned_subject_id, data.assigned_user_id = "authenticated", SUBJECT, assigned
    with pytest.raises(error):
        run(service.resolve_link(None, user_id, TOKEN))  # type: ignore[arg-type]


@pytest.mark.parametrize("missing", ["link", "version"])
def test_missing_link_or_published_version_is_not_found(stored, data, missing):
    if missing == "link":
        stored["row"] = None
    else:
        data.SurveyVersion = None
    with pytest.raises(errors.LinkNotFoundError if missing == "link" else errors.SurveyNotPublishedError):
        run(service.resolve_link(None, None, TOKEN))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "link_type,error", [("general", None), ("private", errors.LinkAlreadyUsedError), ("authenticated", errors.LinkAlreadyUsedError)]
)
def test_only_assigned_links_are_single_use(stored, data, link_type, error):
    data.SurveyLink.link_type = link_type
    data.SurveyLink.assigned_subject_id = SUBJECT if link_type != "general" else None
    data.SurveyLink.used_at = NOW
    if error:
        with pytest.raises(error):
            run(service.resolve_link(None, USER, TOKEN))  # type: ignore[arg-type]
    else:
        assert run(service.resolve_link(None, None, TOKEN)).survey.id == 2  # type: ignore[arg-type]


@pytest.fixture
def assigned(stored, data):
    data.SurveyLink.link_type, data.SurveyLink.assigned_subject_id = "authenticated", SUBJECT
    return stored


def test_verification_binds_account_and_only_stores_a_recognition_hash(assigned, transaction):
    link, token = run(service.verify_link(transaction, USER, TOKEN, None))  # type: ignore[arg-type]
    assert link.id == assigned["row"].SurveyLink.id and transaction.outcome == "committed"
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
        run(service.verify_link(transaction, USER, TOKEN, None))  # type: ignore[arg-type]
    assert assigned["writes"] == [] and transaction.outcome == "rolled back"


def test_an_existing_account_subject_releases_its_account_and_merges_before_binding(assigned, transaction):
    previous_id = SubjectId(UUID(int=30))
    assigned["previous"] = SimpleNamespace(id=previous_id)
    run(service.verify_link(transaction, USER, TOKEN, None))  # type: ignore[arg-type]
    assert assigned["writes"][:3] == [("release", previous_id), ("merge", previous_id, SUBJECT), ("attach", USER, SUBJECT)]


def test_already_bound_accounts_do_not_need_the_old_contact_email(assigned, transaction):
    assigned["subject"].user_id, assigned["subject"].contact_email = USER, None
    run(service.verify_link(transaction, USER, TOKEN, None))  # type: ignore[arg-type]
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
    _, token = run(service.verify_link(transaction, USER, TOKEN, "old-token"))  # type: ignore[arg-type]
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


def test_a_token_write_failure_rolls_the_whole_verification_back(assigned, transaction, monkeypatch):
    async def fail(*args):
        raise RuntimeError("database failure")

    monkeypatch.setattr(repository, "insert_recognition", fail)
    with pytest.raises(RuntimeError, match="database failure"):
        run(service.verify_link(transaction, USER, TOKEN, None))  # type: ignore[arg-type]
    assert transaction.outcome == "rolled back"


def test_canonical_alias_binding_preserves_the_original_email_check(assigned, transaction):
    alias = SimpleNamespace(user_id=None, contact_email="ann@x.io", canonical_subject_id=SUBJECT)
    assigned["assigned"] = alias
    run(service.verify_link(transaction, USER, TOKEN, None))  # type: ignore[arg-type]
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
        run(service.verify_link(transaction, USER, TOKEN, None))  # type: ignore[arg-type]
    assert assigned["writes"] == [] and transaction.outcome == "rolled back"
