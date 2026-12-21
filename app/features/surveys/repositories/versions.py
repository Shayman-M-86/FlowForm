"""Survey version queries for drafting; publishing and archiving are in
publishing.py. Routes reach them only through a survey the permission guard found in
the request's project, so they are scoped to the survey. Deleted versions are
never read."""

from collections.abc import Sequence

from sqlalchemy import Row, bindparam, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer, undefer

from app.models.orm import Survey, SurveyVersion, document_json
from app.models.schema.survey_document import SurveyContent
from app.models.schema.types import SurveyId, SurveyVersionId, UserId

# The survey's version ``version_number``, unless deleted.
LIVE = (
    SurveyVersion.survey_id == bindparam("survey_id"),
    SurveyVersion.version_number == bindparam("version_number"),
    SurveyVersion.deleted_at.is_(None),
)

_LIST_VERSIONS = (
    select(SurveyVersion)
    .where(SurveyVersion.survey_id == bindparam("survey_id"), SurveyVersion.deleted_at.is_(None))
    .order_by(SurveyVersion.version_number)
)


async def list_versions(session: AsyncSession, survey_id: SurveyId) -> Sequence[SurveyVersion]:
    return (await session.scalars(_LIST_VERSIONS, {"survey_id": survey_id})).all()


_GET_VERSION = select(SurveyVersion).where(*LIVE).options(undefer(SurveyVersion.content))


async def get_version(session: AsyncSession, survey_id: SurveyId, version_number: int) -> SurveyVersion | None:
    """The version with its parsed document."""
    return await session.scalar(_GET_VERSION, {"survey_id": survey_id, "version_number": version_number})


_GET_VERSION_DETAIL = (
    select(SurveyVersion, document_json(SurveyVersion.content).label("content_json"))
    .options(defer(SurveyVersion.content, raiseload=True))
    .where(*LIVE)
)


async def get_version_detail(session: AsyncSession, survey_id: SurveyId, version_number: int) -> Row | None:
    """The version with its document as stored JSON text (``content_json``), to
    send on unparsed; the parsed ``content`` is not loaded, and touching it raises."""
    return (await session.execute(_GET_VERSION_DETAIL, {"survey_id": survey_id, "version_number": version_number})).one_or_none()


_LOCK_VERSION = select(SurveyVersion).where(*LIVE).with_for_update(key_share=True).execution_options(populate_existing=True)


async def lock_version(session: AsyncSession, survey_id: SurveyId, version_number: int) -> SurveyVersion | None:
    """The version, locked until the transaction ends. A no-key lock, as
    ``lock_for_publishing`` takes: saves and status changes wait for each other,
    but submission sessions referencing the version are not blocked."""
    return await session.scalar(_LOCK_VERSION, {"survey_id": survey_id, "version_number": version_number})


_LOCK_SURVEY = select(Survey.id).where(Survey.id == bindparam("survey_id")).with_for_update(key_share=True)


async def lock_survey(session: AsyncSession, survey_id: SurveyId) -> None:
    """Serialize changes to the survey's versions until the transaction ends.
    A no-key lock, so submission sessions referencing the survey are not blocked."""
    await session.execute(_LOCK_SURVEY, {"survey_id": survey_id})


_CREATE_VERSION = (
    insert(SurveyVersion)
    .values(
        survey_id=bindparam("survey_id"),
        version_number=select(func.coalesce(func.max(SurveyVersion.version_number), 0) + 1)
        .where(SurveyVersion.survey_id == bindparam("survey_id"))
        .scalar_subquery(),
        status="draft",
        content=bindparam("content"),
        revision=bindparam("revision"),
        created_by_user_id=bindparam("user_id"),
    )
    .returning(SurveyVersion)
    .execution_options(dml_strategy="orm")
)


async def create_version(session: AsyncSession, user_id: UserId, survey_id: SurveyId, content: SurveyContent | None) -> SurveyVersion:
    """A draft numbered after the survey's last version. Hold the survey lock,
    so numbers are given one at a time; the unique (survey_id, version_number)
    constraint backs it."""
    parameters = {"survey_id": survey_id, "content": content, "revision": 0 if content is None else 1, "user_id": user_id}
    return (await session.scalars(_CREATE_VERSION, parameters)).one()


_SAVE_CONTENT = (
    update(SurveyVersion)
    .where(SurveyVersion.id == bindparam("version_id"))
    .values(content=bindparam("content"), revision=SurveyVersion.revision + 1, updated_at=func.now())
    .returning(SurveyVersion)
    .execution_options(populate_existing=True, synchronize_session=False)
)


async def save_content(session: AsyncSession, version_id: SurveyVersionId, content: SurveyContent) -> SurveyVersion:
    return (await session.scalars(_SAVE_CONTENT, {"version_id": version_id, "content": content})).one()
