"""Respondent link resolution, account verification and browser recognition.

Resolution is read-only and never consumes a link or creates a session.
Verification binds the assigned subject to an account and reconciles browser
recognition within a single transaction. Reads take no locks: a concurrent
change to the same subjects makes a write fail (see the repository), and the
transaction rolls back.
"""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from secrets import token_urlsafe

from sqlalchemy import Row
from sqlalchemy.ext.asyncio import AsyncSession

from app.capabilities.respondents import repository
from app.capabilities.respondents.errors import (
    LinkAccountMismatchError,
    LinkAlreadyUsedError,
    LinkAssignmentRequiredError,
    LinkAuthRequiredError,
    LinkEmailMismatchError,
    LinkEmailRequiredError,
    LinkExpiredError,
    LinkInactiveError,
    LinkNotFoundError,
    LinkVerificationRequiredError,
    PrivateSurveyGeneralLinkError,
    SubjectResolutionError,
    SurveyNoResponseStoreError,
    SurveyNotPublishedError,
)
from app.capabilities.respondents.identity import Identity, Recognition
from app.models.orm import ProjectSubject, Survey, SurveyLink, SurveyVersion
from app.models.schema.survey_document import SurveyContent
from app.models.schema.types import ProjectId, SubjectId, Timestamp, UserId

COOKIE_NAME = "flowform_subject_recognition"
COOKIE_MAX_AGE = 365 * 24 * 60 * 60


async def bind_account(
    session: AsyncSession,
    user_id: UserId,
    context: Row,
) -> ProjectSubject:
    """Bind the assigned subject to its verified account."""

    # Resolve the assigned and canonical subjects.
    link, assigned, subject = context.SurveyLink, context.assigned, context.target
    if assigned is None or subject is None:
        raise LinkAssignmentRequiredError

    if subject.canonical_subject_id is not None:
        raise SubjectResolutionError

    # Protect existing account ownership.
    if assigned.user_id not in (None, user_id) or subject.user_id not in (None, user_id):
        raise LinkAccountMismatchError

    if subject.user_id == user_id:
        return subject

    # Verify invitation ownership.
    if assigned.user_id is None:
        if assigned.contact_email is None:
            raise LinkEmailRequiredError

        if context.account_email is None or context.account_email.casefold() != assigned.contact_email.casefold():
            raise LinkEmailMismatchError

    # Consolidate and attach the account.
    previous = context.account_subject

    if previous is not None and previous.id != subject.id:
        await repository.release_account(session, previous.id)
        await repository.merge_subject(session, link.project_id, previous.id, subject.id)

    await repository.attach_account(session, user_id, subject.id)

    return subject


def new_recognition() -> tuple[str, str, Timestamp]:
    """A raw browser token for the cookie, the hash stored for it, and its expiry."""
    token = token_urlsafe(32)
    return token, sha256(token.encode()).hexdigest(), datetime.now(UTC) + timedelta(seconds=COOKIE_MAX_AGE)


async def reconcile_recognition(
    session: AsyncSession,
    subject: ProjectSubject,
    row: Recognition | None,
) -> str | None:
    """Retain a matching browser token or issue a replacement."""

    if row is not None:
        # The browser already recognises the correct subject.
        if row.subject.id == subject.id:
            return None

        source = row.canonical or row.subject

        # Only anonymous histories merge here; account consolidation is bind_account's.
        if source.id != subject.id and source.user_id is None:
            await repository.merge_subject(session, subject.project_id, source.id, subject.id)

        await repository.revoke_recognition(session, row.token_hash)

    # Issue a replacement token and store only its hash.
    new_token, token_hash, expires_at = new_recognition()
    await repository.insert_recognition(session, subject.id, token_hash, expires_at)

    return new_token


def validate_link(link: SurveyLink) -> None:
    """Enforce link requirements shared by resolution and verification."""

    now = datetime.now(UTC)
    if not link.is_active:
        raise LinkInactiveError

    if link.expires_at is not None and link.expires_at <= now:
        raise LinkExpiredError

    if link.assigned_subject_id is not None and link.used_at is not None:
        raise LinkAlreadyUsedError

    if link.link_type != "general" and link.assigned_subject_id is None:
        raise LinkAssignmentRequiredError


def validate_entry(
    survey: Survey, version: SurveyVersion | None, link: SurveyLink | None, user_id: UserId | None, assigned_user_id: UserId | None
) -> tuple[SurveyVersion, SurveyContent]:
    """The published version and its content, when this entry may use them."""
    if link is not None:
        validate_link(link)
        if link.link_type == "authenticated":
            if user_id is None:
                raise LinkAuthRequiredError
            if assigned_user_id is None:
                raise LinkVerificationRequiredError
            if assigned_user_id != user_id:
                raise LinkAccountMismatchError
        if link.link_type == "general" and survey.visibility == "private":
            raise PrivateSurveyGeneralLinkError
    elif survey.visibility != "public":
        raise LinkNotFoundError
    if version is None or version.status != "published" or version.deleted_at is not None or version.content is None:
        raise SurveyNotPublishedError
    if survey.default_response_store_id is None:
        raise SurveyNoResponseStoreError
    return version, version.content


def browser_subject(user_id: UserId | None, recognized: Recognition | None) -> ProjectSubject | None:
    """The subject the browser token names, unless it belongs to another account."""
    if recognized is None:
        return None

    subject = recognized.canonical or recognized.subject
    if subject.canonical_subject_id is not None:
        raise SubjectResolutionError

    if user_id is not None and subject.user_id not in (None, user_id):
        return None

    return subject


async def start_subject(
    session: AsyncSession, user_id: UserId | None, project_id: ProjectId, recognized: Recognition | None
) -> tuple[ProjectSubject, str]:
    """A new subject with its first browser token, replacing any token the browser had."""
    new_token, token_hash, expires_at = new_recognition()
    subject = await repository.create_recognized_subject(session, user_id, project_id, token_urlsafe(12), token_hash, expires_at)

    if recognized is not None:
        await repository.revoke_recognition(session, recognized.token_hash)

    return subject, new_token


async def resolve_subject(
    session: AsyncSession,
    user_id: UserId | None,
    project_id: ProjectId,
    assigned_id: SubjectId | None,
    target: ProjectSubject | None,
    identity: Identity,
) -> tuple[ProjectSubject, str | None]:
    """Resolve identity from the start query; only necessary writes follow.

    target is the assigned subject's canonical subject, read with the entry.
    Without an assignment, the account's subject comes first, then the browser's."""
    recognized = identity.recognition

    if assigned_id is not None:
        if target is None or target.canonical_subject_id is not None:
            raise SubjectResolutionError
        subject = target
    else:
        subject = identity.account_subject or browser_subject(user_id, recognized)
        if subject is None:
            return await start_subject(session, user_id, project_id, recognized)

        if user_id is not None and subject.user_id is None:
            await repository.attach_account(session, user_id, subject.id)

    return subject, await reconcile_recognition(session, subject, recognized)
