"""Survey version queries: drafting, version status and the survey's published
version. Routes reach them only through a survey the permission guard found in
the request's project, so they are scoped to the survey. Deleted versions are
never read."""

from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy import Row, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer, undefer

from app.models.orm import Survey, SurveyVersion, document_json
from app.models.schema.enums import SurveyVersionStatus
from app.models.schema.survey_document import SurveyContent
from app.models.schema.types import SurveyId, SurveyVersionId, UserId


def live(survey_id: SurveyId, version_number: int):
    return (SurveyVersion.survey_id == survey_id, SurveyVersion.version_number == version_number, SurveyVersion.deleted_at.is_(None))


async def list_versions(session: AsyncSession, survey_id: SurveyId) -> Sequence[SurveyVersion]:
    return (
        await session.scalars(
            select(SurveyVersion)
            .where(SurveyVersion.survey_id == survey_id, SurveyVersion.deleted_at.is_(None))
            .order_by(SurveyVersion.version_number)
        )
    ).all()


async def get_version(session: AsyncSession, survey_id: SurveyId, version_number: int) -> SurveyVersion | None:
    """The version with its parsed document."""
    return await session.scalar(select(SurveyVersion).where(*live(survey_id, version_number)).options(undefer(SurveyVersion.content)))


async def get_version_detail(session: AsyncSession, survey_id: SurveyId, version_number: int) -> Row | None:
    """The version with its document as stored JSON text (``content_json``), to
    send on unparsed; the parsed ``content`` is not loaded, and touching it raises."""
    statement = (
        select(SurveyVersion, document_json(SurveyVersion.content).label("content_json"))
        .options(defer(SurveyVersion.content, raiseload=True))
        .where(*live(survey_id, version_number))
    )
    return (await session.execute(statement)).one_or_none()


async def lock_version(session: AsyncSession, survey_id: SurveyId, version_number: int) -> SurveyVersion | None:
    """The version, locked until the transaction ends. A no-key lock, as
    ``lock_for_publishing`` takes: saves and status changes wait for each other,
    but submission sessions referencing the version are not blocked."""
    return await session.scalar(
        select(SurveyVersion).where(*live(survey_id, version_number)).with_for_update(key_share=True).execution_options(populate_existing=True)
    )


async def lock_survey(session: AsyncSession, survey_id: SurveyId) -> None:
    """Serialize changes to the survey's versions until the transaction ends.
    A no-key lock, so submission sessions referencing the survey are not blocked."""
    await session.execute(select(Survey.id).where(Survey.id == survey_id).with_for_update(key_share=True))


async def create_version(session: AsyncSession, user_id: UserId, survey_id: SurveyId, content: SurveyContent | None) -> SurveyVersion:
    """A draft numbered after the survey's last version. Hold the survey lock,
    so numbers are given one at a time; the unique (survey_id, version_number)
    constraint backs it."""
    next_number = select(func.coalesce(func.max(SurveyVersion.version_number), 0) + 1).where(SurveyVersion.survey_id == survey_id).scalar_subquery()
    return (
        await session.scalars(
            insert(SurveyVersion)
            .values(
                survey_id=survey_id,
                version_number=next_number,
                status="draft",
                content=content,
                revision=0 if content is None else 1,
                created_by_user_id=user_id,
            )
            .returning(SurveyVersion)
        )
    ).one()


async def save_content(session: AsyncSession, version_id: SurveyVersionId, content: SurveyContent) -> SurveyVersion:
    return (
        await session.scalars(
            update(SurveyVersion)
            .where(SurveyVersion.id == version_id)
            .values(content=content, revision=SurveyVersion.revision + 1, updated_at=func.now())
            .returning(SurveyVersion)
            .execution_options(populate_existing=True)
        )
    ).one()


async def lock_for_publishing(session: AsyncSession, survey_id: SurveyId, version_number: int) -> Row | None:
    """The version and whether it has a document (``has_content``), with it and
    its survey locked until the transaction ends, so the survey's published
    version changes one at a time. No-key locks, so submission sessions
    referencing them are not blocked."""
    return (
        await session.execute(
            select(SurveyVersion, SurveyVersion.content.is_not(None).label("has_content"))
            .join(Survey, Survey.id == SurveyVersion.survey_id)
            .where(SurveyVersion.survey_id == survey_id, SurveyVersion.version_number == version_number, SurveyVersion.deleted_at.is_(None))
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
    ).one_or_none()


async def set_status(session: AsyncSession, version_id: SurveyVersionId, status: SurveyVersionStatus) -> SurveyVersion:
    published_at = {"published_at": datetime.now(UTC)} if status == "published" else {}
    return (
        await session.scalars(
            update(SurveyVersion)
            .where(SurveyVersion.id == version_id)
            .values(status=status, updated_at=func.now(), **published_at)
            .returning(SurveyVersion)
            .execution_options(populate_existing=True)
        )
    ).one()


async def archive_published(session: AsyncSession, survey_id: SurveyId) -> None:
    """Archive the survey's published version, if it has one."""
    await session.execute(
        update(SurveyVersion)
        .where(SurveyVersion.id == select(Survey.published_version_id).where(Survey.id == survey_id).scalar_subquery())
        .values(status="archived", updated_at=func.now())
    )


async def set_published_version(session: AsyncSession, survey_id: SurveyId, version_id: SurveyVersionId) -> None:
    await session.execute(update(Survey).where(Survey.id == survey_id).values(published_version_id=version_id, updated_at=func.now()))


async def unpublish(session: AsyncSession, survey_id: SurveyId, version_id: SurveyVersionId) -> None:
    """Leave the survey unpublished, if this version is its published one."""
    await session.execute(
        update(Survey)
        .where(Survey.id == survey_id, Survey.published_version_id == version_id)
        .values(published_version_id=None, updated_at=func.now())
    )
