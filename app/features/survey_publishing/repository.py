"""Version status and the survey's published version. Routes reach them only
through a survey the permission guard found in the request's project, so they
are scoped to the survey."""

from datetime import UTC, datetime

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.orm import Survey, SurveyVersion
from app.models.schema.enums import SurveyVersionStatus
from app.models.schema.types import SurveyId, SurveyVersionId


async def lock_version(session: AsyncSession, survey_id: SurveyId, version_number: int) -> SurveyVersion | None:
    """The version, with it and its survey locked until the transaction ends, so
    the survey's published version changes one at a time. No-key locks, so
    submission sessions referencing them are not blocked."""
    return await session.scalar(
        select(SurveyVersion)
        .join(Survey, Survey.id == SurveyVersion.survey_id)
        .where(SurveyVersion.survey_id == survey_id, SurveyVersion.version_number == version_number, SurveyVersion.deleted_at.is_(None))
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )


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
