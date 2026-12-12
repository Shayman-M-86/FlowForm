"""The business rules of the ported survey features, with their repositories stubbed."""

import asyncio
import base64
import hashlib
import json
import zlib
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import create_autospec
from uuid import UUID

import jwt
import msgspec
import pytest
from asyncpg.exceptions import CheckViolationError, ForeignKeyViolationError, UniqueViolationError
from pydantic import SecretStr
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.capabilities.email.errors import EmailNotConfiguredError
from app.capabilities.email.service import EmailService
from app.capabilities.encryption.errors import SubmissionUnavailable
from app.capabilities.survey_invitations.tokens import SurveyInvitations
from app.features.projects import errors as role_errors
from app.features.projects.errors import MemberNotFoundError, SurveyNotFoundError, SurveyRoleNotFoundError
from app.features.projects.repositories import members as member_repository
from app.features.projects.schemas import CreateSurveyRoleRequest
from app.features.projects.services import members, roles
from app.features.subjects import service as participants
from app.features.subjects.errors import ParticipantNotFoundError
from app.features.subjects.schemas import CreateParticipantRequest
from app.features.surveys import errors as drafting
from app.features.surveys import errors as survey_errors
from app.features.surveys.errors import (
    LinkAssignmentError,
    LinkNoRecipientError,
    LinkNotFoundError,
    LinkSubjectUnreachableError,
    PrivateSurveyGeneralLinkError,
    RevisionConflictError,
    SurveyVisibilitySlugError,
    VersionAlreadyArchivedError,
    VersionHasNoContentError,
    VersionNotFoundError,
    VersionNotPublishableError,
)
from app.features.surveys.repositories import links as link_repository
from app.features.surveys.repositories import surveys as survey_repository
from app.features.surveys.schemas import CreateLinkRequest, CreateVersionRequest, SaveContentRequest, UpdateLinkRequest, UpdateSurveyRequest
from app.features.surveys.services import links, surveys, versions
from app.features.surveys.services.compilation import compile_claim
from app.features.surveys.services.surveys import check_visibility_slug
from app.models.schema.survey_document import SurveyContent
from app.models.schema.types import MembershipId, ProjectId, SubjectId, SurveyId, SurveyLinkId, SurveyRoleId, UserId

NOW = datetime.now(UTC)
SUBJECT = UUID(int=7)
USER = UserId(UUID(int=1))
SURVEY = SurveyId(5)
PROJECT = ProjectId(1)


def version(status="draft", content=None, revision=0):
    return SimpleNamespace(
        id=40, version_number=2, status=status, content=content, revision=revision, published_at=None, created_at=NOW, updated_at=NOW
    )


# A draft's document as Postgres returns jsonb text, and what publishing compiles from it.
STORED_DOCUMENT = '{"title": "Study", "sections": []}'
COMPILED = compile_claim(SurveyContent.model_validate_json(STORED_DOCUMENT))


def locked(stored, has_key=True):
    """A version as lock_for_publishing reads it: with its document as text
    and whether its survey has an active key."""
    if stored is None:
        return None
    content_json = None if stored.content is None else STORED_DOCUMENT
    return SimpleNamespace(SurveyVersion=stored, content_json=content_json, has_key=has_key, next_key_version=1)


class Keys:
    """Stands in for SurveyKeys: the keys it creates, or SubmissionUnavailable
    when KMS keys are not configured."""

    def __init__(self, configured=True):
        self.configured = configured
        self.created: list[tuple] = []

    async def create(self, survey_id, version):
        if not self.configured:
            raise SubmissionUnavailable
        self.created.append((survey_id, version))
        return SimpleNamespace(survey_id=survey_id, version=version)


def publish(transaction, keys=None):
    return run(versions.SurveyPublishService(keys or Keys()).publish_version(transaction, SURVEY, 2))  # type: ignore[arg-type]


class Recorder:
    """Stands in for a repository module: named results, and the calls made."""

    def __init__(self, **results):
        self.results = results
        self.calls: list[tuple] = []

    def __getattr__(self, name):
        async def call(*args):
            self.calls.append((name, *args[1:]))
            return self.results.get(name)

        return call


def run(coroutine):
    return asyncio.run(coroutine)


# Surveys ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "current,change,allowed",
    [
        (("private", None), {"title": "T"}, True),
        (("private", None), {"visibility": "public"}, False),
        (("private", None), {"visibility": "public", "public_slug": "s"}, True),
        (("public", "s"), {"visibility": "link_only"}, False),
        (("public", "s"), {"visibility": "link_only", "public_slug": None}, True),
        (("public", "s"), {"public_slug": None}, False),
        (("link_only", None), {"public_slug": "s"}, False),
    ],
)
def test_survey_update_keeps_public_exactly_with_a_slug(current, change, allowed):
    survey = SimpleNamespace(visibility=current[0], public_slug=current[1])
    data = UpdateSurveyRequest.model_validate(change)
    if allowed:
        check_visibility_slug(survey, data)  # type: ignore[arg-type]
    else:
        with pytest.raises(SurveyVisibilitySlugError):
            check_visibility_slug(survey, data)  # type: ignore[arg-type]


# Versions --------------------------------------------------------------------


def test_new_draft_copies_the_content_of_copy_from(monkeypatch, transaction):
    content = SurveyContent(title="Study", sections=[])
    repo = Recorder(get_version=version(status="published", content=content), create_version=version())
    monkeypatch.setattr(versions, "repository", repo)
    run(versions.create_version(transaction, USER, SURVEY, CreateVersionRequest(copy_from=1)))  # type: ignore[arg-type]
    assert repo.calls == [("lock_survey", 5), ("get_version", 5, 1), ("create_version", USER, 5, content)]
    assert transaction.outcome == "committed"


def test_copy_from_a_missing_version_is_not_found(monkeypatch, transaction):
    monkeypatch.setattr(versions, "repository", Recorder())
    with pytest.raises(drafting.VersionNotFoundError):
        run(versions.create_version(transaction, USER, SURVEY, CreateVersionRequest(copy_from=9)))  # type: ignore[arg-type]
    assert transaction.outcome == "rolled back"


@pytest.mark.parametrize(
    "stored,error",
    [
        (version(revision=3), RevisionConflictError),
        (version(status="published", revision=2), drafting.VersionNotDraftError),
        (None, drafting.VersionNotFoundError),
    ],
)
def test_content_saves_only_over_the_read_revision_of_a_draft(monkeypatch, transaction, stored, error):
    repo = Recorder(lock_version=stored)
    monkeypatch.setattr(versions, "repository", repo)
    with pytest.raises(error):
        run(versions.save_content(transaction, SURVEY, 2, SaveContentRequest(expected_revision=2, content=SurveyContent(title="Study", sections=[]))))  # type: ignore[arg-type]
    assert not any(call[0] == "save_content" for call in repo.calls)


@pytest.mark.parametrize(
    "stored,error",
    [
        (None, VersionNotFoundError),
        (version(status="published", content={}), VersionNotPublishableError),
        (version(content=None), VersionHasNoContentError),
    ],
)
def test_only_a_draft_with_content_is_published(monkeypatch, transaction, stored, error):
    repo = Recorder(lock_for_publishing=locked(stored))
    monkeypatch.setattr(versions, "publishing", repo)
    with pytest.raises(error):
        publish(transaction)
    assert [call[0] for call in repo.calls] == ["lock_for_publishing"]


def test_publishing_archives_the_previous_version_first(monkeypatch, transaction):
    repo = Recorder(lock_for_publishing=locked(version(content={})), set_published=version(status="published", content={}))
    monkeypatch.setattr(versions, "publishing", repo)
    keys = Keys()
    assert publish(transaction, keys).status == "published"
    assert repo.calls == [
        ("lock_for_publishing", 5, 2),
        ("archive_published", 5),
        ("set_published_version", 5, 40),
        ("set_published", 40, COMPILED),
    ]
    assert keys.created == []


def test_first_publication_creates_the_surveys_first_key(monkeypatch, transaction):
    repo = Recorder(lock_for_publishing=locked(version(content={}), has_key=False), set_published=version(status="published", content={}))
    monkeypatch.setattr(versions, "publishing", repo)
    keys = Keys()
    publish(transaction, keys)
    assert keys.created == [(5, 1)]
    assert [call[0] for call in repo.calls] == ["lock_for_publishing", "insert_key", "archive_published", "set_published_version", "set_published"]
    assert transaction.outcome == "committed"


def test_first_publication_is_refused_without_kms_keys(monkeypatch, transaction):
    repo = Recorder(lock_for_publishing=locked(version(content={}), has_key=False))
    monkeypatch.setattr(versions, "publishing", repo)
    with pytest.raises(SubmissionUnavailable):
        publish(transaction, Keys(configured=False))
    assert [call[0] for call in repo.calls] == ["lock_for_publishing"]
    assert transaction.outcome == "rolled back"


def test_archiving_unpublishes_and_refuses_an_archived_version(monkeypatch, transaction):
    repo = Recorder(lock_for_archiving=version(status="published", content={}), set_status=version(status="archived"))
    monkeypatch.setattr(versions, "publishing", repo)
    run(versions.archive_version(transaction, SURVEY, 2))  # type: ignore[arg-type]
    assert repo.calls[1:] == [("unpublish", 5, 40), ("set_status", 40, "archived")]
    monkeypatch.setattr(versions, "publishing", Recorder(lock_for_archiving=version(status="archived")))
    with pytest.raises(VersionAlreadyArchivedError):
        run(versions.archive_version(transaction, SURVEY, 2))  # type: ignore[arg-type]


# Links -----------------------------------------------------------------------


SECRET = SecretStr("s" * 32)


def link_row(email=None, subject=SUBJECT, link_type="private", visibility="link_only", account=None):
    link = SimpleNamespace(
        id=UUID(int=1),
        project_id=1,
        survey_id=5,
        name="Wave",
        token="secret-token",
        is_active=True,
        link_type=link_type,
        assignment_source="manual",
        assigned_subject_id=subject,
        expires_at=None,
        used_at=None,
        emailed_at=NOW,
        created_at=NOW,
    )
    return SimpleNamespace(SurveyLink=link, survey_visibility=visibility, assigned_subject_email=email, assigned_subject_user_id=account)


def intro_row(title="Study", description=None):
    return SimpleNamespace(title=title, description=description)


def link_service(email=None):
    return links.SurveyLinkService(email or Email(), SurveyInvitations(SECRET), "https://app.test/")  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "row,error",
    [
        (link_row(subject=None, link_type="general"), None),
        (link_row("p@x.io"), None),
        (link_row(account=USER, link_type="authenticated", visibility="private"), None),
        (link_row(subject=None, link_type="general", visibility="private"), PrivateSurveyGeneralLinkError),
        (link_row(), LinkSubjectUnreachableError),
    ],
)
def test_a_written_link_keeps_the_link_rules(row, error):
    if error is None:
        links.check_link(row, assigning=True)
    else:
        with pytest.raises(error):
            links.check_link(row, assigning=True)


def test_an_unreachable_subject_is_refused_only_when_being_assigned():
    links.check_link(link_row(), assigning=False)  # type: ignore[arg-type]


class Email:
    def __init__(self):
        self.sent: list[dict] = []

    async def send(self, **message):
        self.sent.append(message)


def fragment(url):
    path, _, fragment = url.partition("#")
    parts = dict(part.split("=", 1) for part in fragment.split("&"))
    return path, parts["invitation"], parts["welcome"]


def unpack(welcome):
    return json.loads(zlib.decompress(base64.urlsafe_b64decode(welcome + "=" * (-len(welcome) % 4)), -15))


def get_url(repo, monkeypatch):
    monkeypatch.setattr(links, "repository", repo)
    return run(link_service().get_url(None, 1, 5, UUID(int=1))).url  # type: ignore[arg-type]


def test_a_link_url_carries_its_token_a_signed_invitation_and_the_welcome_page(monkeypatch):
    repo = Recorder(get_link=link_row().SurveyLink, get_intro=intro_row("Sleep study", "How do you sleep?"))
    path, invitation, welcome = fragment(get_url(repo, monkeypatch))
    assert [call[0] for call in repo.calls] == ["get_link", "get_intro"]
    assert path == "https://app.test/respond"
    assert unpack(welcome) == {"title": "Sleep study", "description": "How do you sleep?"}
    claims = SurveyInvitations(SECRET).verify(invitation).model_dump(mode="json")
    assert jwt.get_unverified_header(invitation)["typ"] == SurveyInvitations.media_type
    assert claims["link_id"] == str(UUID(int=1)) and claims["survey_id"] == 5 and claims["project_id"] == 1
    assert claims["link_type"] == "private" and claims["subject_id"] == str(SUBJECT)
    assert claims["welcome"] == base64.urlsafe_b64encode(hashlib.sha256(welcome.encode()).digest()).rstrip(b"=").decode()


def test_a_link_gives_the_same_url_within_the_same_second(monkeypatch):
    monkeypatch.setattr(links, "time", lambda: 1_798_000_000)
    repo = Recorder(get_link=link_row().SurveyLink, get_intro=intro_row())
    first, again = get_url(repo, monkeypatch), get_url(repo, monkeypatch)
    assert first == again
    assert unpack(fragment(first)[2]) == {"title": "Study"}


def test_the_url_of_a_missing_link_is_not_found_without_reading_the_survey(monkeypatch):
    repo = Recorder(get_intro=intro_row())
    with pytest.raises(LinkNotFoundError):
        get_url(repo, monkeypatch)
    assert [call[0] for call in repo.calls] == ["get_link"]


def test_links_are_read_without_their_token_or_survey(monkeypatch):
    repo = Recorder(list_links=[link_row(), link_row(subject=None, link_type="general"), link_row("p@x.io")])
    monkeypatch.setattr(links, "repository", repo)
    listed = run(link_service().list_links(None, 1, 5))  # type: ignore[arg-type]
    assert len(listed) == 3
    assert [call[0] for call in repo.calls] == ["list_links"]
    assert all("url" not in msgspec.structs.asdict(link) and "token" not in msgspec.structs.asdict(link) for link in listed)


def test_sending_emails_the_subject_its_url_then_marks_the_link(monkeypatch, transaction):
    email = Email()
    repo = Recorder(mark_emailed=link_row("p@x.io"), get_intro=intro_row(title="Sleep study"))
    monkeypatch.setattr(links, "repository", repo)
    sent = run(link_service(email).send_email(transaction, 1, 5, UUID(int=1)))  # type: ignore[arg-type]
    assert sent.emailed_at == NOW and "url" not in msgspec.structs.asdict(sent)
    assert email.sent[0]["to"] == "p@x.io" and email.sent[0]["survey_name"] == "Sleep study"
    assert fragment(email.sent[0]["survey_url"])[0] == "https://app.test/respond"
    assert [call[0] for call in repo.calls] == ["mark_emailed", "get_intro"]


def test_a_link_without_a_recipient_is_not_sent(monkeypatch, transaction):
    """Its ``emailed_at`` is rolled back with the transaction the refusal ends."""
    email = Email()
    repo = Recorder(mark_emailed=link_row(None), get_intro=intro_row())
    monkeypatch.setattr(links, "repository", repo)
    with pytest.raises(LinkNoRecipientError):
        run(link_service(email).send_email(transaction, 1, 5, UUID(int=1)))  # type: ignore[arg-type]
    assert email.sent == []


def test_a_link_is_not_marked_emailed_when_email_is_disabled(monkeypatch, transaction):
    """The real service with no sender refuses inside the transaction, so ``emailed_at`` rolls back."""
    monkeypatch.setattr(links, "repository", Recorder(mark_emailed=link_row("p@x.io"), get_intro=intro_row()))
    with pytest.raises(EmailNotConfiguredError):
        run(link_service(EmailService(None, "ap-southeast-2")).send_email(transaction, 1, 5, UUID(int=1)))  # type: ignore[arg-type]
    assert transaction.outcome == "rolled back"


def test_a_link_update_is_one_write_checked_as_it_leaves_the_link(monkeypatch, transaction):
    service = link_service()
    repo = Recorder(update_link=link_row("p@x.io"))
    monkeypatch.setattr(links, "repository", repo)
    assert run(service.update_link(transaction, 1, 5, UUID(int=1), UpdateLinkRequest(name="Renamed"))).name == "Wave"  # type: ignore[arg-type]
    assert [call[0] for call in repo.calls] == ["update_link"]
    monkeypatch.setattr(links, "repository", Recorder())
    with pytest.raises(LinkNotFoundError):
        run(service.update_link(transaction, 1, 5, UUID(int=1), UpdateLinkRequest(name="Renamed")))  # type: ignore[arg-type]


# Survey members --------------------------------------------------------------


def violation(constraint):
    cause = ForeignKeyViolationError("violates foreign key")
    cause.constraint_name = constraint  # type: ignore[arg-type]
    orig = Exception()
    orig.__cause__ = cause
    return IntegrityError("insert", {}, orig)


@pytest.mark.parametrize(
    "constraint,error",
    [
        ("fk_survey_membership_roles_survey_same_project", SurveyNotFoundError),
        ("fk_survey_membership_roles_membership_same_project", MemberNotFoundError),
        ("fk_survey_membership_roles_role_same_project", SurveyRoleNotFoundError),
        ("some_other_constraint", IntegrityError),
    ],
)
def test_a_missing_reference_names_what_the_project_lacks(constraint, error):
    failure = violation(constraint)
    session = create_autospec(AsyncSession, instance=True)
    session.execute.side_effect = failure
    with pytest.raises(error) as raised:
        run(member_repository.set_role(session, PROJECT, SURVEY, MembershipId(1), SurveyRoleId(3)))
    assert raised.value is failure if error is IntegrityError else raised.value.__cause__ is failure


# Single-statement deletes and writes without a read-back ---------------------


@pytest.mark.parametrize(
    "constraint,expected",
    [
        ("fk_submission_sessions_survey_same_project", survey_errors.SurveyHasSubmissionsError),
        ("fk_submission_sessions_version_same_survey", survey_errors.SurveyHasSubmissionsError),
        ("fk_submission_sessions_key_version_same_survey", survey_errors.SurveyHasSubmissionsError),
        ("unexpected_constraint", IntegrityError),
    ],
)
def test_a_survey_delete_refused_by_submission_sessions_is_a_conflict(constraint, expected):
    error = violation(constraint)
    session = create_autospec(AsyncSession, instance=True)
    session.scalar.side_effect = error
    with pytest.raises(expected) as raised:
        run(survey_repository.delete_survey(session, PROJECT, SURVEY))
    assert raised.value is error if expected is IntegrityError else raised.value.__cause__ is error


@pytest.mark.parametrize(
    "module,call,error",
    [
        (surveys, lambda t: surveys.delete_survey(t, PROJECT, SURVEY), survey_errors.SurveyNotFoundError),
        (roles, lambda t: roles.delete_survey_role(t, PROJECT, SurveyRoleId(3)), role_errors.SurveyRoleNotFoundError),
        (participants, lambda t: participants.remove_participant(t, PROJECT, SubjectId(SUBJECT)), ParticipantNotFoundError),
    ],
)
def test_deleting_what_the_project_lacks_is_not_found(monkeypatch, transaction, module, call, error):
    monkeypatch.setattr(module, "repository", Recorder())
    with pytest.raises(error):
        run(call(transaction))


def test_members_are_listed_without_looking_up_a_survey_that_has_them(monkeypatch, transaction):
    repo = Recorder(list_assignments=["member"])
    monkeypatch.setattr(members, "repository", repo)
    assert run(members.list_survey_members(transaction, 1, SURVEY)) == ["member"]  # type: ignore[arg-type]
    assert [call[0] for call in repo.calls] == ["list_assignments"]
    monkeypatch.setattr(members, "repository", Recorder(list_assignments=[], survey_exists=False))
    with pytest.raises(SurveyNotFoundError):
        run(members.list_survey_members(transaction, 1, SURVEY))  # type: ignore[arg-type]


def test_a_new_survey_role_is_read_from_what_was_written(monkeypatch, transaction):
    role = SimpleNamespace(id=3, project_id=1, name="Reviewer", description=None, created_at=NOW)
    repo = Recorder(create_survey_role=role)
    monkeypatch.setattr(roles, "repository", repo)
    data = CreateSurveyRoleRequest(name="Reviewer", permissions=frozenset({"survey:view", "survey:edit"}))
    read = run(roles.create_survey_role(transaction, 1, data))  # type: ignore[arg-type]
    assert read.permissions == ["survey:edit", "survey:view"]
    assert [call[0] for call in repo.calls] == ["create_survey_role", "assign_survey_permissions"]


def test_a_participant_is_created_as_a_subject_enrolled_with_its_email(monkeypatch, transaction):
    repo = Recorder(insert_participant="participant")
    monkeypatch.setattr(participants, "repository", repo)
    run(participants.create_participant(transaction, PROJECT, CreateParticipantRequest(email="ann@example.com")))  # type: ignore[arg-type]
    columns = repo.calls[0][2]
    assert columns["contact_email"] == "ann@example.com" and columns["subject_code"].startswith("sub_")


@pytest.mark.parametrize("operation", ["insert", "update"])
@pytest.mark.parametrize(
    "driver_error,constraint,expected",
    [
        (CheckViolationError, "ck_survey_links_assignment", LinkAssignmentError),
        (ForeignKeyViolationError, "fk_survey_links_assigned_subject_same_project", survey_errors.SubjectNotFoundError),
        (UniqueViolationError, "survey_links_token_key", survey_errors.LinkTokenConflictError),
        (UniqueViolationError, "unexpected_constraint", IntegrityError),
    ],
)
def test_link_writes_raise_known_constraint_errors_and_propagate_unknown_ones(operation, driver_error, constraint, expected):
    cause = driver_error("write rejected")
    cause.constraint_name = constraint  # type: ignore[arg-type]
    original = Exception()
    original.__cause__ = cause
    error = IntegrityError("write", {}, original)

    session = create_autospec(AsyncSession, instance=True)
    session.execute.side_effect = error
    with pytest.raises(expected) as failure:
        if operation == "insert":
            run(link_repository.insert_link(session, PROJECT, SURVEY, CreateLinkRequest(name="Wave"), "token"))
        else:
            run(link_repository.update_link(session, PROJECT, SURVEY, SurveyLinkId(UUID(int=1)), {"name": "Renamed"}))
    if expected is IntegrityError:
        assert failure.value is error and failure.value.__cause__ is not error
    else:
        assert failure.value.__cause__ is error
