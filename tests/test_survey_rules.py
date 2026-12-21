"""The business rules of the ported survey features, with their repositories stubbed."""

import asyncio
import base64
import hashlib
import json
import zlib
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast
from uuid import UUID

import jwt
import msgspec
import pytest
from pydantic import SecretStr

from app.capabilities.email.errors import EmailNotConfiguredError
from app.capabilities.email.service import EmailService
from app.capabilities.encryption.errors import SubmissionUnavailable
from app.capabilities.survey_invitations.tokens import SurveyInvitations
from app.features.projects import errors as role_errors
from app.features.projects.errors import SurveyNotFoundError
from app.features.projects.repositories import roles as role_repository
from app.features.projects.schemas import CreateRoleRequest, CreateSurveyRoleRequest
from app.features.projects.services import members, roles
from app.features.subjects import service as participants
from app.features.subjects.errors import ParticipantNotFoundError
from app.features.subjects.schemas import CreateParticipantRequest
from app.features.surveys import errors as survey_errors
from app.features.surveys.errors import (
    LinkNoRecipientError,
    LinkNotFoundError,
    LinkSubjectUnreachableError,
    PrivateSurveyGeneralLinkError,
    RevisionConflictError,
    SurveyVisibilitySlugError,
    VersionAlreadyArchivedError,
    VersionHasNoContentError,
    VersionNotDraftError,
    VersionNotFoundError,
    VersionNotPublishableError,
)
from app.features.surveys.schemas import CreateVersionRequest, SaveContentRequest, UpdateLinkRequest, UpdateSurveyRequest
from app.features.surveys.services import links, surveys, versions
from app.features.surveys.services.compilation import compile_claim
from app.features.surveys.services.surveys import check_visibility_slug
from app.models.schema.enums import SurveyPermission
from app.models.schema.survey_document import SurveyContent
from app.models.schema.types import ProjectId, SubjectId, SurveyId, SurveyLinkId, SurveyRoleId, UserId
from tests.conftest import Transaction, session

NOW = datetime.now(UTC)
SUBJECT = UUID(int=7)
USER = UserId(UUID(int=1))
SURVEY = SurveyId(5)
PROJECT = ProjectId(1)
LINK = SurveyLinkId(UUID(int=1))
SECRET = SecretStr("s" * 32)


def run(coroutine):
    return asyncio.run(coroutine)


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

    @property
    def names(self) -> list[str]:
        return [call[0] for call in self.calls]


# Surveys ---------------------------------------------------------------------


def test_survey_update_keeps_public_exactly_with_a_slug():
    for current, change, allowed in [
        (("private", None), {"title": "T"}, True),
        (("private", None), {"visibility": "public"}, False),
        (("private", None), {"visibility": "public", "public_slug": "s"}, True),
        (("public", "s"), {"visibility": "link_only"}, False),
        (("public", "s"), {"visibility": "link_only", "public_slug": None}, True),
        (("public", "s"), {"public_slug": None}, False),
        (("link_only", None), {"public_slug": "s"}, False),
    ]:
        survey = cast(Any, SimpleNamespace(visibility=current[0], public_slug=current[1]))
        data = UpdateSurveyRequest.model_validate(change)
        if allowed:
            check_visibility_slug(survey, data)
        else:
            with pytest.raises(SurveyVisibilitySlugError):
                check_visibility_slug(survey, data)


# Versions --------------------------------------------------------------------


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


def publish(monkeypatch, repo: Recorder, keys: Keys, transaction: Transaction):
    monkeypatch.setattr(versions, "publishing", repo)
    return run(versions.SurveyPublishService(cast(Any, keys)).publish_version(session(transaction), SURVEY, 2))


def test_new_drafts_copy_an_existing_version(monkeypatch, transaction):
    content = SurveyContent(title="Study", sections=[])
    repo = Recorder(get_version=version(status="published", content=content), create_version=version())
    monkeypatch.setattr(versions, "repository", repo)
    run(versions.create_version(session(transaction), USER, SURVEY, CreateVersionRequest(copy_from=1)))
    assert repo.calls == [("lock_survey", 5), ("get_version", 5, 1), ("create_version", USER, 5, content)]
    assert transaction.outcome == "committed"

    missing = Transaction()
    monkeypatch.setattr(versions, "repository", Recorder())
    with pytest.raises(VersionNotFoundError):
        run(versions.create_version(session(missing), USER, SURVEY, CreateVersionRequest(copy_from=9)))
    assert missing.outcome == "rolled back"


def test_content_saves_only_over_the_read_revision_of_a_draft(monkeypatch):
    request = SaveContentRequest(expected_revision=2, content=SurveyContent(title="Study", sections=[]))
    for stored, error in [
        (version(revision=3), RevisionConflictError),
        (version(status="published", revision=2), VersionNotDraftError),
        (None, VersionNotFoundError),
    ]:
        repo = Recorder(lock_version=stored)
        monkeypatch.setattr(versions, "repository", repo)
        with pytest.raises(error):
            run(versions.save_content(session(Transaction()), SURVEY, 2, request))
        assert "save_content" not in repo.names


def test_only_a_draft_with_content_is_published(monkeypatch):
    for stored, error in [
        (None, VersionNotFoundError),
        (version(status="published", content={}), VersionNotPublishableError),
        (version(content=None), VersionHasNoContentError),
    ]:
        repo = Recorder(lock_for_publishing=locked(stored))
        with pytest.raises(error):
            publish(monkeypatch, repo, Keys(), Transaction())
        assert repo.names == ["lock_for_publishing"]


def test_publishing_archives_the_previous_version_and_creates_the_first_key(monkeypatch):
    published = version(status="published", content={})
    keys, transaction = Keys(), Transaction()
    repo = Recorder(lock_for_publishing=locked(version(content={})), set_published=published)
    assert publish(monkeypatch, repo, keys, transaction).status == "published"
    assert repo.calls == [("lock_for_publishing", 5, 2), ("archive_published", 5), ("set_published_version", 5, 40), ("set_published", 40, COMPILED)]
    assert keys.created == []

    repo = Recorder(lock_for_publishing=locked(version(content={}), has_key=False), set_published=published)
    publish(monkeypatch, repo, keys, transaction)
    assert keys.created == [(5, 1)]
    assert repo.names == ["lock_for_publishing", "insert_key", "archive_published", "set_published_version", "set_published"]
    assert transaction.outcome == "committed"

    refused, repo = Transaction(), Recorder(lock_for_publishing=locked(version(content={}), has_key=False))
    with pytest.raises(SubmissionUnavailable):
        publish(monkeypatch, repo, Keys(configured=False), refused)
    assert repo.names == ["lock_for_publishing"] and refused.outcome == "rolled back"


def test_archiving_unpublishes_and_refuses_an_archived_version(monkeypatch, transaction):
    repo = Recorder(lock_for_archiving=version(status="published", content={}), set_status=version(status="archived"))
    monkeypatch.setattr(versions, "publishing", repo)
    run(versions.archive_version(session(transaction), SURVEY, 2))
    assert repo.calls[1:] == [("unpublish", 5, 40), ("set_status", 40, "archived")]
    monkeypatch.setattr(versions, "publishing", Recorder(lock_for_archiving=version(status="archived")))
    with pytest.raises(VersionAlreadyArchivedError):
        run(versions.archive_version(session(transaction), SURVEY, 2))


# Links -----------------------------------------------------------------------


def link_row(email=None, subject=SUBJECT, link_type="private", visibility="link_only", account=None) -> Any:
    link = SimpleNamespace(
        id=LINK,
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


class Email:
    def __init__(self):
        self.sent: list[dict] = []

    async def send(self, **message):
        self.sent.append(message)


def link_service(monkeypatch, repo: Recorder, email: Any = None) -> links.SurveyLinkService:
    monkeypatch.setattr(links, "repository", repo)
    return links.SurveyLinkService(cast(EmailService, email or Email()), SurveyInvitations(SECRET), "https://app.test/")


def fragment(url):
    path, _, fragment = url.partition("#")
    parts = dict(part.split("=", 1) for part in fragment.split("&"))
    return path, parts["invitation"], parts["welcome"]


def unpack(welcome):
    return json.loads(zlib.decompress(base64.urlsafe_b64decode(welcome + "=" * (-len(welcome) % 4)), -15))


def test_a_written_link_keeps_the_link_rules():
    for row in [
        link_row(subject=None, link_type="general"),
        link_row("p@x.io"),
        link_row(account=USER, link_type="authenticated", visibility="private"),
    ]:
        links.check_link(row, assigning=True)
    with pytest.raises(PrivateSurveyGeneralLinkError):
        links.check_link(link_row(subject=None, link_type="general", visibility="private"), assigning=True)
    with pytest.raises(LinkSubjectUnreachableError):
        links.check_link(link_row(), assigning=True)
    links.check_link(link_row(), assigning=False)  # unreachable only matters when assigning


def test_a_link_url_carries_its_token_a_signed_invitation_and_the_welcome_page(monkeypatch):
    repo = Recorder(get_link=link_row().SurveyLink, get_intro=intro_row("Sleep study", "How do you sleep?"))
    path, invitation, welcome = fragment(run(link_service(monkeypatch, repo).get_url(session(None), PROJECT, SURVEY, LINK)).url)
    assert repo.names == ["get_link", "get_intro"]
    assert path == "https://app.test/respond"
    assert unpack(welcome) == {"title": "Sleep study", "description": "How do you sleep?"}
    claims = SurveyInvitations(SECRET).verify(invitation).model_dump(mode="json")
    assert jwt.get_unverified_header(invitation)["typ"] == SurveyInvitations.media_type
    assert claims["link_id"] == str(LINK) and claims["survey_id"] == 5 and claims["project_id"] == 1
    assert claims["link_type"] == "private" and claims["subject_id"] == str(SUBJECT)
    assert claims["welcome"] == base64.urlsafe_b64encode(hashlib.sha256(welcome.encode()).digest()).rstrip(b"=").decode()

    monkeypatch.setattr(links, "time", lambda: 1_798_000_000)
    service = link_service(monkeypatch, Recorder(get_link=link_row().SurveyLink, get_intro=intro_row()))
    first, again = (run(service.get_url(session(None), PROJECT, SURVEY, LINK)).url for _ in range(2))
    assert first == again, "the same URL within the same second"
    assert unpack(fragment(first)[2]) == {"title": "Study"}

    repo = Recorder(get_intro=intro_row())
    with pytest.raises(LinkNotFoundError):
        run(link_service(monkeypatch, repo).get_url(session(None), PROJECT, SURVEY, LINK))
    assert repo.names == ["get_link"]


def test_links_are_listed_without_their_token_or_url(monkeypatch):
    repo = Recorder(list_links=[link_row(), link_row(subject=None, link_type="general"), link_row("p@x.io")])
    listed = run(link_service(monkeypatch, repo).list_links(session(None), PROJECT, SURVEY))
    assert len(listed) == 3 and repo.names == ["list_links"]
    assert all({"url", "token"}.isdisjoint(msgspec.structs.asdict(link)) for link in listed)


def test_sending_emails_the_subject_its_url_then_marks_the_link(monkeypatch, transaction):
    email = Email()
    repo = Recorder(mark_emailed=link_row("p@x.io"), get_intro=intro_row(title="Sleep study"))
    sent = run(link_service(monkeypatch, repo, email).send_email(session(transaction), PROJECT, SURVEY, LINK))
    assert sent.emailed_at == NOW and "url" not in msgspec.structs.asdict(sent)
    assert email.sent[0]["to"] == "p@x.io" and email.sent[0]["survey_name"] == "Sleep study"
    assert fragment(email.sent[0]["survey_url"])[0] == "https://app.test/respond"
    assert repo.names == ["mark_emailed", "get_intro"]


def test_a_link_is_not_sent_without_a_recipient_or_a_sender(monkeypatch):
    """Both refuse inside the transaction, so the link's ``emailed_at`` rolls back."""
    email, transaction = Email(), Transaction()
    with pytest.raises(LinkNoRecipientError):
        run(
            link_service(monkeypatch, Recorder(mark_emailed=link_row(None), get_intro=intro_row()), email).send_email(
                session(transaction), PROJECT, SURVEY, LINK
            )
        )
    assert email.sent == [] and transaction.outcome == "rolled back"

    transaction = Transaction()
    service = link_service(monkeypatch, Recorder(mark_emailed=link_row("p@x.io"), get_intro=intro_row()), EmailService(None, "ap-southeast-2"))
    with pytest.raises(EmailNotConfiguredError):
        run(service.send_email(session(transaction), PROJECT, SURVEY, LINK))
    assert transaction.outcome == "rolled back"


def test_a_link_update_is_one_write_checked_as_it_leaves_the_link(monkeypatch, transaction):
    repo = Recorder(update_link=link_row("p@x.io"))
    assert (
        run(link_service(monkeypatch, repo).update_link(session(transaction), PROJECT, SURVEY, LINK, UpdateLinkRequest(name="Renamed"))).name
        == "Wave"
    )
    assert repo.names == ["update_link"]
    with pytest.raises(LinkNotFoundError):
        run(link_service(monkeypatch, Recorder()).update_link(session(transaction), PROJECT, SURVEY, LINK, UpdateLinkRequest(name="Renamed")))


# Members, roles and participants ----------------------------------------------


def test_deleting_what_the_project_lacks_is_not_found(monkeypatch):
    for module, call, error in [
        (surveys, lambda t: surveys.delete_survey(t, PROJECT, SURVEY), survey_errors.SurveyNotFoundError),
        (roles, lambda t: roles.delete_survey_role(t, PROJECT, SurveyRoleId(3)), role_errors.SurveyRoleNotFoundError),
        (participants, lambda t: participants.remove_participant(t, PROJECT, SubjectId(SUBJECT)), ParticipantNotFoundError),
    ]:
        monkeypatch.setattr(module, "repository", Recorder())
        with pytest.raises(error):
            run(call(session(Transaction())))


def test_members_are_listed_without_looking_up_a_survey_that_has_them(monkeypatch, transaction):
    repo = Recorder(list_assignments=["member"])
    monkeypatch.setattr(members, "repository", repo)
    assert run(members.list_survey_members(session(transaction), PROJECT, SURVEY)) == ["member"]
    assert repo.names == ["list_assignments"]
    monkeypatch.setattr(members, "repository", Recorder(list_assignments=[], survey_exists=False))
    with pytest.raises(SurveyNotFoundError):
        run(members.list_survey_members(session(transaction), PROJECT, SURVEY))


def test_a_new_role_is_read_from_what_was_written(monkeypatch):
    role = SimpleNamespace(id=3, project_id=1, name="Reviewer", description=None, is_system_role=False, created_at=NOW)
    permissions: frozenset[SurveyPermission] = frozenset({"survey:view", "survey:edit"})
    for kind, request in [("project", CreateRoleRequest), ("survey", CreateSurveyRoleRequest)]:
        repo = Recorder(**{f"create_{kind}_role": role})
        for name in (f"create_{kind}_role", f"assign_{kind}_permissions"):
            monkeypatch.setattr(role_repository, name, getattr(repo, name))
        transaction = Transaction()
        read = run(getattr(roles, f"create_{kind}_role")(transaction, PROJECT, request(name="Reviewer", permissions=permissions)))
        assert read.permissions == ["survey:edit", "survey:view"]
        assert repo.names == [f"create_{kind}_role", f"assign_{kind}_permissions"]
        assert transaction.outcome == "committed"


def test_a_participant_is_created_as_a_subject_enrolled_with_its_email(monkeypatch, transaction):
    repo = Recorder(insert_participant="participant")
    monkeypatch.setattr(participants, "repository", repo)
    run(participants.create_participant(session(transaction), PROJECT, CreateParticipantRequest(email="ann@example.com")))
    columns = repo.calls[0][2]
    assert columns["contact_email"] == "ann@example.com" and columns["subject_code"].startswith("sub_")
