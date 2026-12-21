"""Respondent access, account association and catalogue queries."""

from sqlalchemy import Row, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer, load_only

from app.models.orm import ProjectSubject, Survey, SurveyKeyVersion, SurveyLink, SurveyVersion, User, document_json
from app.models.schema.types import Slug, SubjectId, SurveyLinkId, UserId

# An entry reads its published document as JSON text (``content_json``) to send
# it on unparsed; the parsed ``content`` is never loaded, and touching it raises.
SENT_DOCUMENT = defer(SurveyVersion.content, raiseload=True)
# An entry reads its survey's active key for the access token, public keys
# only; touching a wrapped private key raises.
PUBLIC_KEYS = load_only(
    SurveyKeyVersion.survey_id,
    SurveyKeyVersion.version,
    SurveyKeyVersion.protocol_version,
    SurveyKeyVersion.public_key,
    SurveyKeyVersion.linkage_public_key,
    raiseload=True,
)


ENTRY = (
    select(Survey, SurveyVersion, document_json(SurveyVersion.content).label("content_json"), SurveyKeyVersion)
    .select_from(Survey)
    .outerjoin(SurveyVersion, SurveyVersion.id == Survey.published_version_id)
    .outerjoin(SurveyKeyVersion, (SurveyKeyVersion.survey_id == Survey.id) & SurveyKeyVersion.retired_at.is_(None))
    .options(SENT_DOCUMENT, PUBLIC_KEYS)
)


async def get_entry(session: AsyncSession, link_id: SurveyLinkId) -> Row | None:
    statement = (
        ENTRY.add_columns(SurveyLink, ProjectSubject.user_id.label("assigned_user_id"))
        .join(SurveyLink, SurveyLink.survey_id == Survey.id)
        .outerjoin(ProjectSubject, ProjectSubject.id == SurveyLink.assigned_subject_id)
        .where(SurveyLink.id == link_id)
    )
    return (await session.execute(statement)).one_or_none()


async def get_public_entry(session: AsyncSession, public_slug: Slug) -> Row | None:
    statement = ENTRY.where(Survey.visibility == "general", Survey.public_slug == public_slug)
    return (await session.execute(statement)).one_or_none()


async def list_public(session: AsyncSession, offset: int, limit: int) -> list[Survey]:
    return list(await session.scalars(select(Survey).where(Survey.visibility == "general").order_by(Survey.id).offset(offset).limit(limit)))


async def count_public(session: AsyncSession) -> int:
    return await session.scalar(select(func.count()).select_from(Survey).where(Survey.visibility == "general")) or 0


async def association(session: AsyncSession, user_id: UserId, link_id: SurveyLinkId) -> Row | None:
    statement = (
        select(SurveyLink, ProjectSubject, User.email, User.email_verified)
        .join(ProjectSubject, ProjectSubject.id == SurveyLink.assigned_subject_id)
        .join(User, User.id == user_id)
        .where(SurveyLink.id == link_id, SurveyLink.require_authentication)
        .with_for_update()
    )
    return (await session.execute(statement)).one_or_none()


async def associate_account(session: AsyncSession, user_id: UserId, subject_id: SubjectId) -> None:
    """The association query holds the subject lock until commit."""
    await session.execute(update(ProjectSubject).where(ProjectSubject.id == subject_id).values(user_id=user_id))
