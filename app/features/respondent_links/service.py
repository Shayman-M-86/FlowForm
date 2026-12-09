"""Respondent link resolution, account verification and browser recognition.

Resolution is read-only and never consumes a link or creates a session.
Verification binds the assigned subject to an account and reconciles browser
recognition within a single transaction.
"""

from hashlib import sha256

from sqlalchemy.ext.asyncio import AsyncSession

from app.capabilities.respondents import repository
from app.capabilities.respondents.identity import identity_of
from app.capabilities.respondents.service import bind_account, reconcile_recognition, validate_entry, validate_link
from app.features.respondent_links.errors import (
    LinkAuthRequiredError,
    LinkNotFoundError,
)
from app.features.respondent_links.schemas import (
    LinkRead,
    PublishedVersionRead,
    ResolvedLink,
    SurveyRead,
)
from app.models.schema.types import SurveyLinkToken, UserId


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

    validate_entry(survey, version, link, user_id, row.assigned_user_id)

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
        token_hash = sha256(recognition_token.encode()).hexdigest() if recognition_token is not None else None
        context = await repository.get_verification(session, user_id, token, token_hash)
        if context is None:
            raise LinkNotFoundError
        link = context.SurveyLink

        validate_link(link)

        if link.link_type != "authenticated":
            raise LinkAuthRequiredError

        subject = await bind_account(session, user_id, context)
        identity = identity_of(context)
        recognized = identity.recognition
        previous = identity.account_subject
        if token_hash is not None and recognized is not None and previous is not None and previous.id != subject.id:
            # Binding merged an existing account subject. Re-read recognition
            # so reconciliation observes that write, including its new alias.
            recognized = await repository.get_recognition(session, subject.project_id, token_hash)
        raw_token = await reconcile_recognition(session, subject, recognized)

        return LinkRead.model_validate(link), raw_token
