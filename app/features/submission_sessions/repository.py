"""Core session persistence; no independent transaction ownership."""

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.orm import ResponseStore, SubmissionSession, SurveyKeyVersion
from app.models.orm.survey_link import SurveyLink
from app.models.schema.types import ResponseStoreId, SubmissionSessionId, SurveyId, SurveyKeyVersionId, SurveyLinkId, Timestamp


async def get_store(session: AsyncSession, store_id: ResponseStoreId, project_id: int) -> ResponseStore | None:
    return await session.scalar(
        select(ResponseStore).where(ResponseStore.id == store_id, ResponseStore.project_id == project_id, ResponseStore.is_active.is_(True))
    )


async def active_key(session: AsyncSession, survey_id: SurveyId) -> SurveyKeyVersion | None:
    return await session.scalar(
        select(SurveyKeyVersion)
        .where(SurveyKeyVersion.survey_id == survey_id, SurveyKeyVersion.retired_at.is_(None))
        .order_by(SurveyKeyVersion.version.desc())
        .limit(1)
    )


async def next_key_version(session: AsyncSession, survey_id: SurveyId) -> SurveyKeyVersionId:
    return SurveyKeyVersionId(
        (
            await session.execute(select(func.coalesce(func.max(SurveyKeyVersion.version), 0)).where(SurveyKeyVersion.survey_id == survey_id))
        ).scalar_one()
        + 1
    )


async def insert_key(session: AsyncSession, key: SurveyKeyVersion) -> SurveyKeyVersion | None:
    """The key as inserted. None when the survey got an active key concurrently:
    the insert waits for that transaction, and the active-key index refuses the
    second key."""
    values = {column.key: getattr(key, column.key) for column in SurveyKeyVersion.__table__.columns if column.key != "created_at"}
    return await session.scalar(insert(SurveyKeyVersion).values(values).on_conflict_do_nothing().returning(SurveyKeyVersion))


async def create_session(session: AsyncSession, session_id: SubmissionSessionId, record: SubmissionSession, started_at: Timestamp) -> None:
    record.id, record.started_at = session_id, started_at
    session.add(record)
    await session.flush()


async def consume_link(session: AsyncSession, link_id: SurveyLinkId) -> SurveyLinkId | None:
    """Claim a single-use link. None when it was already used. A concurrent
    claim waits for this row and then finds used_at set."""
    return await session.scalar(
        update(SurveyLink).where(SurveyLink.id == link_id, SurveyLink.used_at.is_(None)).values(used_at=func.now()).returning(SurveyLink.id)
    )


async def lock_completion(session: AsyncSession, token_hash: str) -> SubmissionSession | None:
    return await session.scalar(select(SubmissionSession).where(SubmissionSession.completion_token_hash == token_hash).with_for_update())


async def get_key(session: AsyncSession, survey_id: SurveyId, version: SurveyKeyVersionId) -> SurveyKeyVersion:
    return (await session.scalars(select(SurveyKeyVersion).where(SurveyKeyVersion.survey_id == survey_id, SurveyKeyVersion.version == version))).one()


async def mark_completed(session: AsyncSession, session_id: SubmissionSessionId, revision: int, completed_at: Timestamp) -> None:
    await session.execute(
        update(SubmissionSession)
        .where(SubmissionSession.id == session_id)
        .values(session_status="completed", completed_at=completed_at, completion_revision=revision)
    )
