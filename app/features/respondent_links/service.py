"""Respondent link resolution, account verification and browser recognition.

Resolution is read-only and never consumes a link or creates a session.
Verification binds the assigned subject to an account and reconciles browser
recognition within a single transaction.
"""

from sqlalchemy.ext.asyncio import AsyncSession

from app.capabilities.respondents import repository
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
        link = await repository.get_link(session, token)

        if link is None:
            raise LinkNotFoundError

        validate_link(link)

        if link.link_type != "authenticated":
            raise LinkAuthRequiredError

        subject = await bind_account(session, user_id, link)
        raw_token = await reconcile_recognition(session, user_id, subject, recognition_token)

        return LinkRead.model_validate(link), raw_token
