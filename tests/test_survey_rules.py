"""The business rules of the ported survey features, with their repositories stubbed."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import UUID

import pytest
from asyncpg.exceptions import ForeignKeyViolationError
from sqlalchemy.exc import IntegrityError

from app.features.participants import service as participants
from app.features.participants.errors import ParticipantNotFoundError
from app.features.participants.schemas import CreateParticipantRequest
from app.features.survey_links import service as links
from app.features.survey_links.errors import (
    LinkAssignmentError,
    LinkNoRecipientError,
    LinkNotFoundError,
    LinkSubjectUnreachableError,
    PrivateSurveyGeneralLinkError,
)
from app.features.survey_links.schemas import UpdateLinkRequest
from app.features.survey_members import service as members
from app.features.survey_members.errors import MemberNotFoundError, SurveyNotFoundError, SurveyRoleNotFoundError
from app.features.survey_members.repository import missing_reference
from app.features.survey_publishing import service as publishing
from app.features.survey_publishing.errors import VersionAlreadyArchivedError, VersionHasNoContentError, VersionNotDraftError, VersionNotFoundError
from app.features.survey_roles import errors as role_errors
from app.features.survey_roles import service as roles
from app.features.survey_roles.schemas import CreateSurveyRoleRequest
from app.features.survey_versions import errors as drafting
from app.features.survey_versions import service as versions
from app.features.survey_versions.errors import RevisionConflictError
from app.features.survey_versions.schemas import CreateVersionRequest, SaveContentRequest
from app.features.surveys import errors as survey_errors
from app.features.surveys import service as surveys
from app.features.surveys.errors import SurveyVisibilitySlugError
from app.features.surveys.repository import blocked_by_submission_sessions
from app.features.surveys.schemas import UpdateSurveyRequest
from app.features.surveys.service import check_visibility_slug
from app.models.schema.survey_document import SurveyContent
from app.models.schema.types import ProjectId, SubjectId, SurveyId, SurveyRoleId, UserId

NOW = datetime.now(UTC)
SUBJECT = UUID(int=7)
USER = UserId(UUID(int=1))
SURVEY = SurveyId(5)
PROJECT = ProjectId(1)


def version(status="draft", content=None, revision=0):
    return SimpleNamespace(
        id=40, version_number=2, status=status, content=content, revision=revision, published_at=None, created_at=NOW, updated_at=NOW
    )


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
        (version(status="published", content={}), VersionNotDraftError),
        (version(content=None), VersionHasNoContentError),
    ],
)
def test_only_a_draft_with_content_is_published(monkeypatch, transaction, stored, error):
    repo = Recorder(lock_version=stored)
    monkeypatch.setattr(publishing, "repository", repo)
    with pytest.raises(error):
        run(publishing.publish_version(transaction, SURVEY, 2))  # type: ignore[arg-type]
    assert [call[0] for call in repo.calls] == ["lock_version"]


def test_publishing_archives_the_previous_version_first(monkeypatch, transaction):
    repo = Recorder(lock_version=version(content={}), set_status=version(status="published", content={}))
    monkeypatch.setattr(publishing, "repository", repo)
    assert run(publishing.publish_version(transaction, SURVEY, 2)).status == "published"  # type: ignore[arg-type]
    assert repo.calls == [
        ("lock_version", 5, 2),
        ("archive_published", 5),
        ("set_published_version", 5, 40),
        ("set_status", 40, "published"),
    ]


def test_archiving_unpublishes_and_refuses_an_archived_version(monkeypatch, transaction):
    repo = Recorder(lock_version=version(status="published", content={}), set_status=version(status="archived"))
    monkeypatch.setattr(publishing, "repository", repo)
    run(publishing.archive_version(transaction, SURVEY, 2))  # type: ignore[arg-type]
    assert repo.calls[1:] == [("unpublish", 5, 40), ("set_status", 40, "archived")]
    monkeypatch.setattr(publishing, "repository", Recorder(lock_version=version(status="archived")))
    with pytest.raises(VersionAlreadyArchivedError):
        run(publishing.archive_version(transaction, SURVEY, 2))  # type: ignore[arg-type]


# Links -----------------------------------------------------------------------


def link_row(email=None, subject=SUBJECT, link_type="private", visibility="link_only", account=None):
    """A link as a write returns it, with what the link rules read."""
    link = SimpleNamespace(
        id=UUID(int=1),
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
    return SimpleNamespace(
        SurveyLink=link, survey_title="Study", survey_visibility=visibility, assigned_subject_email=email, assigned_subject_user_id=account
    )


@pytest.mark.parametrize(
    "row,error",
    [
        (link_row(subject=None, link_type="general"), None),
        (link_row("p@x.io"), None),
        (link_row(account=USER, link_type="authenticated", visibility="private"), None),
        (link_row("p@x.io", link_type="general", visibility="public"), LinkAssignmentError),
        (link_row(subject=None, visibility="public"), LinkAssignmentError),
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


def test_a_link_shows_its_token_only_inside_its_url():
    read = links.SurveyLinkService(Email(), "https://app.test/").read(link_row(None))  # type: ignore[arg-type]
    assert read.url == "https://app.test/respond/secret-token"
    assert "token" not in read.model_dump()


def test_sending_emails_the_subject_then_marks_the_link(monkeypatch, transaction):
    email = Email()
    repo = Recorder(mark_emailed=link_row("p@x.io"))
    monkeypatch.setattr(links, "repository", repo)
    sent = run(links.SurveyLinkService(email, "https://app.test").send_email(transaction, 1, 5, UUID(int=1)))  # type: ignore[arg-type]
    assert sent.emailed_at == NOW
    assert email.sent[0]["to"] == "p@x.io" and email.sent[0]["survey_url"] == "https://app.test/respond/secret-token"
    assert [call[0] for call in repo.calls] == ["mark_emailed"]


def test_a_link_without_a_recipient_is_not_sent(monkeypatch, transaction):
    """Its ``emailed_at`` is rolled back with the transaction the refusal ends."""
    email = Email()
    repo = Recorder(mark_emailed=link_row(None))
    monkeypatch.setattr(links, "repository", repo)
    with pytest.raises(LinkNoRecipientError):
        run(links.SurveyLinkService(email, "https://app.test").send_email(transaction, 1, 5, UUID(int=1)))  # type: ignore[arg-type]
    assert email.sent == []


def test_a_link_update_is_one_write_checked_as_it_leaves_the_link(monkeypatch, transaction):
    service = links.SurveyLinkService(Email(), "https://app.test")  # type: ignore[arg-type]
    repo = Recorder(update_link=link_row("p@x.io"))
    monkeypatch.setattr(links, "repository", repo)
    assert run(service.update_link(transaction, 1, 5, UUID(int=1), UpdateLinkRequest(name="Renamed"))).name == "Wave"  # type: ignore[arg-type]
    assert [call[0] for call in repo.calls] == ["update_link"]
    monkeypatch.setattr(links, "repository", Recorder(update_link=link_row(link_type="general")))
    with pytest.raises(LinkAssignmentError):
        run(service.update_link(transaction, 1, 5, UUID(int=1), UpdateLinkRequest(link_type="general")))  # type: ignore[arg-type]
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
        ("some_other_constraint", None),
    ],
)
def test_a_missing_reference_names_what_the_project_lacks(constraint, error):
    assert missing_reference(violation(constraint)) is error


# Single-statement deletes and writes without a read-back ---------------------


def test_a_survey_delete_refused_by_submission_sessions_is_a_conflict():
    error = violation("fk_submission_sessions_survey_same_project")
    error.orig.__cause__.table_name = "submission_sessions"  # type: ignore[union-attr]
    assert blocked_by_submission_sessions(error)
    other = violation("some_other_constraint")
    other.orig.__cause__.table_name = "survey_links"  # type: ignore[union-attr]
    assert not blocked_by_submission_sessions(other)


@pytest.mark.parametrize(
    "module,call,error",
    [
        (surveys, lambda t: surveys.delete_survey(t, PROJECT, SURVEY), survey_errors.SurveyNotFoundError),
        (roles, lambda t: roles.delete_role(t, PROJECT, SurveyRoleId(3)), role_errors.SurveyRoleNotFoundError),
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
    assert run(members.list_members(transaction, 1, SURVEY)) == ["member"]  # type: ignore[arg-type]
    assert [call[0] for call in repo.calls] == ["list_assignments"]
    monkeypatch.setattr(members, "repository", Recorder(list_assignments=[], survey_exists=False))
    with pytest.raises(SurveyNotFoundError):
        run(members.list_members(transaction, 1, SURVEY))  # type: ignore[arg-type]


def test_a_new_survey_role_is_read_from_what_was_written(monkeypatch, transaction):
    role = SimpleNamespace(id=3, project_id=1, name="Reviewer", description=None, created_at=NOW)
    repo = Recorder(create_role=role)
    monkeypatch.setattr(roles, "repository", repo)
    data = CreateSurveyRoleRequest(name="Reviewer", permissions=frozenset({"survey:view", "survey:edit"}))
    read = run(roles.create_role(transaction, 1, data))  # type: ignore[arg-type]
    assert read.permissions == ["survey:edit", "survey:view"]
    assert [call[0] for call in repo.calls] == ["create_role", "assign_permissions"]


def test_a_participant_is_created_as_a_subject_enrolled_with_its_email(monkeypatch, transaction):
    repo = Recorder(insert_participant="participant")
    monkeypatch.setattr(participants, "repository", repo)
    run(participants.create_participant(transaction, PROJECT, CreateParticipantRequest(email="ann@example.com")))  # type: ignore[arg-type]
    columns = repo.calls[0][2]
    assert columns["contact_email"] == "ann@example.com" and columns["subject_code"].startswith("sub_")
