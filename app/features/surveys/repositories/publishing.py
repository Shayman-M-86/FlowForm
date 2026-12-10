"""Survey version publication queries: version status, the survey's published
version and its first encryption key. Scoped to the survey as in versions.py."""

from datetime import UTC, datetime

from sqlalchemy import Row, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.surveys.repositories.versions import live
from app.models.orm import Survey, SurveyKeyVersion, SurveyVersion, document_json
from app.models.schema.enums import SurveyVersionStatus
from app.models.schema.types import SurveyId, SurveyVersionId


async def lock_for_archiving(session: AsyncSession, survey_id: SurveyId, version_number: int) -> SurveyVersion | None:
    """The version, with it and its survey locked until the transaction ends, so
    the survey's published version changes one at a time. No-key locks, so
    submission sessions referencing them are not blocked."""
    return await session.scalar(
        select(SurveyVersion)
        .join(Survey, Survey.id == SurveyVersion.survey_id)
        .where(*live(survey_id, version_number))
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )


async def lock_for_publishing(session: AsyncSession, survey_id: SurveyId, version_number: int) -> Row | None:
    """The version, its document as stored JSON text or None (``content_json``),
    to compile its answer definitions from, whether its survey has an active
    key (``has_key``) and the survey's next key version (``next_key_version``),
    locked as in lock_for_archiving. The key columns
    are read as the statement began: a publication that waited for this lock
    may not see a key committed meanwhile, and its insert_key then does nothing."""
    keys = select(SurveyKeyVersion).where(SurveyKeyVersion.survey_id == survey_id)
    return (
        await session.execute(
            select(
                SurveyVersion,
                document_json(SurveyVersion.content).label("content_json"),
                keys.where(SurveyKeyVersion.retired_at.is_(None)).exists().label("has_key"),
                keys.with_only_columns(func.coalesce(func.max(SurveyKeyVersion.version), 0) + 1).scalar_subquery().label("next_key_version"),
            )
            .join(Survey, Survey.id == SurveyVersion.survey_id)
            .where(*live(survey_id, version_number))
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
    ).one_or_none()


async def insert_key(session: AsyncSession, key: SurveyKeyVersion) -> None:
    """Insert the survey's first key, unless a racing publication inserted one:
    the active-key index (or the version key) refuses the second, and nothing
    is written."""
    values = {column.key: getattr(key, column.key) for column in SurveyKeyVersion.__table__.columns if column.key != "created_at"}
    await session.execute(insert(SurveyKeyVersion).values(values).on_conflict_do_nothing())


async def set_status(session: AsyncSession, version_id: SurveyVersionId, status: SurveyVersionStatus) -> SurveyVersion:
    return (
        await session.scalars(
            update(SurveyVersion)
            .where(SurveyVersion.id == version_id)
            .values(status=status, updated_at=func.now())
            .returning(SurveyVersion)
            .execution_options(populate_existing=True)
        )
    ).one()


async def set_published(session: AsyncSession, version_id: SurveyVersionId, answer_definitions: str) -> SurveyVersion:
    """Publish the version with its compiled answer definitions, which session
    starts copy into submission credentials."""
    return (
        await session.scalars(
            update(SurveyVersion)
            .where(SurveyVersion.id == version_id)
            .values(status="published", published_at=datetime.now(UTC), answer_definitions=answer_definitions, updated_at=func.now())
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
