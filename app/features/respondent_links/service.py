"""Respondent link resolution, account verification and browser recognition.

Resolution is read-only and never consumes a link or creates a session.
Verification binds the assigned subject to an account and reconciles browser
recognition within a single transaction.
"""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from secrets import token_urlsafe

from sqlalchemy.ext.asyncio import AsyncSession

from app.features.respondent_links import repository
from app.features.respondent_links.errors import (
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
from app.features.respondent_links.schemas import (
    LinkRead,
    PublishedVersionRead,
    ResolvedLink,
    SurveyRead,
)
from app.models.orm import ProjectSubject, SurveyLink
from app.models.schema.types import SurveyLinkToken, UserId
from app.repositories import users

COOKIE_NAME = "flowform_subject_recognition"
COOKIE_MAX_AGE = 365 * 24 * 60 * 60


async def resolve_link(
    session: AsyncSession,
    user_id: UserId | None,
    token: SurveyLinkToken,
) -> ResolvedLink:
    """Resolve a respondent link without modifying its state."""

    row = await repository.get_resolution(session, token)

    if row is None:
        raise LinkNotFoundError

    link = row.SurveyLink
    survey = row.Survey
    version = row.SurveyVersion

    _validate_link(link)

    # Account authentication and ownership.
    if link.link_type == "authenticated":
        if user_id is None:
            raise LinkAuthRequiredError
        if row.assigned_user_id is None:
            raise LinkVerificationRequiredError
        if row.assigned_user_id != user_id:
            raise LinkAccountMismatchError

    # Survey availability.
    if link.link_type == "general" and survey.visibility == "private":
        raise PrivateSurveyGeneralLinkError

    if version is None or version.status != "published" or version.deleted_at is not None or version.content is None:
        raise SurveyNotPublishedError

    if survey.default_response_store_id is None:
        raise SurveyNoResponseStoreError

    return ResolvedLink(
        link=LinkRead.model_validate(link),
        survey=SurveyRead.model_validate(survey),
        published_version=PublishedVersionRead.model_validate(version),
    )


async def verify_link(
    session: AsyncSession,
    user_id: UserId,
    token: SurveyLinkToken,
    recognition_token: str | None,
) -> tuple[LinkRead, str | None]:
    """Bind an authenticated link and reconcile browser recognition."""

    async with session.begin():
        link = await repository.lock_link(session, token)

        if link is None:
            raise LinkNotFoundError

        _validate_link(link)

        if link.link_type != "authenticated":
            raise LinkAuthRequiredError

        subject = await bind_account(session, user_id, link)
        raw_token = await reconcile_recognition(session, user_id, subject, recognition_token)

        return LinkRead.model_validate(link), raw_token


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
        await repository.merge_subject(session, link.project_id, previous.id, subject.id)

    await repository.attach_account(session, user_id, subject.id)

    return subject


async def reconcile_recognition(
    session: AsyncSession,
    user_id: UserId,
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

        # Browser recognition does not grant ownership of another account.
        if source.id != subject.id and source.user_id in (None, user_id):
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


def _validate_link(link: SurveyLink) -> None:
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
