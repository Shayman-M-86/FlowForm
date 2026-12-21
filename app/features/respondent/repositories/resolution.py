"""Respondent access, account association and catalogue queries."""

from sqlalchemy import Integer, Row, bindparam, func, select, update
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

# The survey with its published version and active key; a link or a public slug
# completes it below.
ENTRY = (
    select(Survey, SurveyVersion, document_json(SurveyVersion.content).label("content_json"), SurveyKeyVersion)
    .select_from(Survey)
    .outerjoin(SurveyVersion, SurveyVersion.id == Survey.published_version_id)
    .outerjoin(SurveyKeyVersion, (SurveyKeyVersion.survey_id == Survey.id) & SurveyKeyVersion.retired_at.is_(None))
    .options(SENT_DOCUMENT, PUBLIC_KEYS)
)


_GET_ENTRY = (
    ENTRY.add_columns(SurveyLink, ProjectSubject.user_id.label("assigned_user_id"))
    .join(SurveyLink, SurveyLink.survey_id == Survey.id)
    .outerjoin(ProjectSubject, ProjectSubject.id == SurveyLink.assigned_subject_id)
    .where(SurveyLink.id == bindparam("link_id"))
)


async def get_entry(session: AsyncSession, link_id: SurveyLinkId) -> Row | None:
    return (await session.execute(_GET_ENTRY, {"link_id": link_id})).one_or_none()


_GET_PUBLIC_ENTRY = ENTRY.where(Survey.visibility == "general", Survey.public_slug == bindparam("public_slug"))


async def get_public_entry(session: AsyncSession, public_slug: Slug) -> Row | None:
    return (await session.execute(_GET_PUBLIC_ENTRY, {"public_slug": public_slug})).one_or_none()


_LIST_PUBLIC = (
    select(Survey)
    .where(Survey.visibility == "general")
    .order_by(Survey.id)
    .offset(bindparam("offset", type_=Integer))
    .limit(bindparam("limit", type_=Integer))
)


async def list_public(session: AsyncSession, offset: int, limit: int) -> list[Survey]:
    return list(await session.scalars(_LIST_PUBLIC, {"offset": offset, "limit": limit}))


_COUNT_PUBLIC = select(func.count()).select_from(Survey).where(Survey.visibility == "general")


async def count_public(session: AsyncSession) -> int:
    return await session.scalar(_COUNT_PUBLIC) or 0


_ASSOCIATION = (
    select(SurveyLink, ProjectSubject, User.email, User.email_verified)
    .join(ProjectSubject, ProjectSubject.id == SurveyLink.assigned_subject_id)
    .join(User, User.id == bindparam("user_id"))
    .where(SurveyLink.id == bindparam("link_id"), SurveyLink.require_authentication)
    .with_for_update()
)


async def association(session: AsyncSession, user_id: UserId, link_id: SurveyLinkId) -> Row | None:
    return (await session.execute(_ASSOCIATION, {"user_id": user_id, "link_id": link_id})).one_or_none()


_ASSOCIATE_ACCOUNT = (
    update(ProjectSubject)
    .where(ProjectSubject.id == bindparam("subject_id"))
    .values(user_id=bindparam("user_id"))
    .execution_options(synchronize_session=False)
)


async def associate_account(session: AsyncSession, user_id: UserId, subject_id: SubjectId) -> None:
    """The association query holds the subject lock until commit."""
    await session.execute(_ASSOCIATE_ACCOUNT, {"user_id": user_id, "subject_id": subject_id})
