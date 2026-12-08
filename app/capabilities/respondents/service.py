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
from app.models.orm import ProjectSubject, Survey, SurveyLink, SurveyVersion
from app.models.schema.types import ProjectId, SubjectId, UserId
from app.repositories import users

COOKIE_NAME = "flowform_subject_recognition"
COOKIE_MAX_AGE = 365 * 24 * 60 * 60


async def bind_account(
    session: AsyncSession,
    user_id: UserId,
    link: SurveyLink,
) -> ProjectSubject:
    """Bind the assigned subject to its verified account."""

    # Resolve the assigned and canonical subjects.
    subjects = await repository.get_assigned_subjects(session, link.project_id, link.assigned_subject_id)

    if subjects is None:
        raise LinkAssignmentRequiredError

    assigned, subject = subjects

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

        account = await users.get_identity(session, user_id)

        if account is None or account.email.casefold() != assigned.contact_email.casefold():
            raise LinkEmailMismatchError

    # Consolidate and attach the account.
    previous = await repository.get_user_subject(session, user_id, link.project_id)

    if previous is not None and previous.id != subject.id:
        await repository.release_account(session, previous.id)
        await repository.merge_subject(session, link.project_id, previous.id, subject.id)

    await repository.attach_account(session, user_id, subject.id)

    return subject


async def reconcile_recognition(
    session: AsyncSession,
    user_id: UserId | None,
    subject: ProjectSubject,
    raw_token: str | None,
) -> str | None:
    """Retain a matching browser token or issue a replacement."""

    row = None

    if raw_token is not None:
        token_hash = sha256(raw_token.encode()).hexdigest()
        row = await repository.get_recognition(session, subject.project_id, token_hash)

    if row is not None:
        # The browser already recognises the correct subject.
        if row.subject.id == subject.id:
            return None

        source = row.canonical or row.subject

        # Only anonymous histories merge here; account consolidation is bind_account's.
        if source.id != subject.id and source.user_id is None:
            await repository.merge_subject(session, subject.project_id, source.id, subject.id)

        await repository.revoke_recognition(session, row.ProjectSubjectToken.token_hash)

    # Issue a replacement token and store only its hash.
    new_token = token_urlsafe(32)
    expires_at = datetime.now(UTC) + timedelta(seconds=COOKIE_MAX_AGE)

    await repository.insert_recognition(
        session,
        subject.id,
        sha256(new_token.encode()).hexdigest(),
        expires_at,
    )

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
) -> SurveyVersion:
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
    return version


async def resolve_subject(
    session: AsyncSession, user_id: UserId | None, project_id: ProjectId, assigned_id: SubjectId | None, raw_token: str | None
) -> tuple[ProjectSubject, str | None]:
    if assigned_id is not None:
        pair = await repository.get_assigned_subjects(session, project_id, assigned_id)
        if pair is None or pair[1].canonical_subject_id is not None:
            raise SubjectResolutionError
        target = pair[1]
        return target, await reconcile_recognition(session, user_id, target, raw_token)

    target = await repository.get_user_subject(session, user_id, project_id) if user_id is not None else None
    if target is not None:
        return target, await reconcile_recognition(session, user_id, target, raw_token)

    recognized = await repository.get_recognition(session, project_id, sha256(raw_token.encode()).hexdigest()) if raw_token else None
    candidate = (recognized.canonical or recognized.subject) if recognized is not None else None
    if candidate is not None and candidate.canonical_subject_id is not None:
        raise SubjectResolutionError
    if candidate is not None and user_id is not None and candidate.user_id not in (None, user_id):
        candidate = None
    if candidate is None:
        target = await repository.create_subject(session, project_id, user_id, token_urlsafe(12))
    else:
        target = candidate
        if user_id is not None and target.user_id is None:
            await repository.attach_account(session, user_id, target.id)
    if recognized is not None and recognized.subject.id == target.id:
        return target, None
    return target, await reconcile_recognition(session, user_id, target, raw_token)
