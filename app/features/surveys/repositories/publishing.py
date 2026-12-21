"""Survey version publication queries: version status, the survey's published
version and its first encryption key. Scoped to the survey as in versions.py."""

from datetime import UTC, datetime

from sqlalchemy import Row, bindparam, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.surveys.repositories.versions import LIVE
from app.models.orm import Survey, SurveyKeyVersion, SurveyVersion, document_json
from app.models.schema.enums import SurveyVersionStatus
from app.models.schema.types import SurveyId, SurveyVersionId

_LOCK_FOR_ARCHIVING = (
    select(SurveyVersion)
    .join(Survey, Survey.id == SurveyVersion.survey_id)
    .where(*LIVE)
    .with_for_update(key_share=True)
    .execution_options(populate_existing=True)
)


async def lock_for_archiving(session: AsyncSession, survey_id: SurveyId, version_number: int) -> SurveyVersion | None:
    """The version, with it and its survey locked until the transaction ends, so
    the survey's published version changes one at a time. No-key locks, so
    submission sessions referencing them are not blocked."""
    return await session.scalar(_LOCK_FOR_ARCHIVING, {"survey_id": survey_id, "version_number": version_number})


KEYS = select(SurveyKeyVersion).where(SurveyKeyVersion.survey_id == bindparam("survey_id"))
_LOCK_FOR_PUBLISHING = (
    select(
        SurveyVersion,
        document_json(SurveyVersion.content).label("content_json"),
        KEYS.where(SurveyKeyVersion.retired_at.is_(None)).exists().label("has_key"),
        KEYS.with_only_columns(func.coalesce(func.max(SurveyKeyVersion.version), 0) + 1).scalar_subquery().label("next_key_version"),
    )
    .join(Survey, Survey.id == SurveyVersion.survey_id)
    .where(*LIVE)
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
    return (await session.execute(_LOCK_FOR_PUBLISHING, {"survey_id": survey_id, "version_number": version_number})).one_or_none()


KEY_COLUMNS = [column.key for column in SurveyKeyVersion.__table__.columns if column.key != "created_at"]
_INSERT_KEY = (
    insert(SurveyKeyVersion).values({key: bindparam(key) for key in KEY_COLUMNS}).on_conflict_do_nothing().execution_options(dml_strategy="orm")
)


async def insert_key(session: AsyncSession, key: SurveyKeyVersion) -> None:
    """Insert the survey's first key, unless a racing publication inserted one:
    the active-key index (or the version key) refuses the second, and nothing
    is written."""
    await session.execute(_INSERT_KEY, {column: getattr(key, column) for column in KEY_COLUMNS})


_SET_STATUS = (
    update(SurveyVersion)
    .where(SurveyVersion.id == bindparam("version_id"))
    .values(status=bindparam("status"), updated_at=func.now())
    .returning(SurveyVersion)
    .execution_options(populate_existing=True, synchronize_session=False)
)


async def set_status(session: AsyncSession, version_id: SurveyVersionId, status: SurveyVersionStatus) -> SurveyVersion:
    return (await session.scalars(_SET_STATUS, {"version_id": version_id, "status": status})).one()


_SET_PUBLISHED = (
    update(SurveyVersion)
    .where(SurveyVersion.id == bindparam("version_id"))
    .values(
        status="published",
        published_at=bindparam("published_at"),
        answer_definitions=bindparam("answer_definitions"),
        updated_at=func.now(),
    )
    .returning(SurveyVersion)
    .execution_options(populate_existing=True, synchronize_session=False)
)


async def set_published(session: AsyncSession, version_id: SurveyVersionId, answer_definitions: str) -> SurveyVersion:
    """Publish the version with its compiled answer definitions, which session
    starts copy into submission credentials."""
    parameters = {"version_id": version_id, "published_at": datetime.now(UTC), "answer_definitions": answer_definitions}
    return (await session.scalars(_SET_PUBLISHED, parameters)).one()


# ``survey_id`` names a survey_versions column, so the survey is ``where_survey_id``.
_ARCHIVE_PUBLISHED = (
    update(SurveyVersion)
    .where(SurveyVersion.id == select(Survey.published_version_id).where(Survey.id == bindparam("where_survey_id")).scalar_subquery())
    .values(status="archived", updated_at=func.now())
    .execution_options(synchronize_session=False)
)


async def archive_published(session: AsyncSession, survey_id: SurveyId) -> None:
    """Archive the survey's published version, if it has one."""
    await session.execute(_ARCHIVE_PUBLISHED, {"where_survey_id": survey_id})


_SET_PUBLISHED_VERSION = (
    update(Survey)
    .where(Survey.id == bindparam("survey_id"))
    .values(published_version_id=bindparam("version_id"), updated_at=func.now())
    .execution_options(synchronize_session=False)
)


async def set_published_version(session: AsyncSession, survey_id: SurveyId, version_id: SurveyVersionId) -> None:
    await session.execute(_SET_PUBLISHED_VERSION, {"survey_id": survey_id, "version_id": version_id})


_UNPUBLISH = (
    update(Survey)
    .where(Survey.id == bindparam("survey_id"), Survey.published_version_id == bindparam("version_id"))
    .values(published_version_id=None, updated_at=func.now())
    .execution_options(synchronize_session=False)
)


async def unpublish(session: AsyncSession, survey_id: SurveyId, version_id: SurveyVersionId) -> None:
    """Leave the survey unpublished, if this version is its published one."""
    await session.execute(_UNPUBLISH, {"survey_id": survey_id, "version_id": version_id})
