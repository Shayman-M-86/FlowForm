"""Core session persistence; no independent transaction ownership."""

from dataclasses import dataclass

from sqlalchemy import Row, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from app.capabilities.survey_access.tokens import SurveyAccessClaims
from app.models.orm import ProjectSubject, ResponseStore, SubmissionSession, Survey, SurveyKeyVersion, SurveyVersion, document_json
from app.models.orm.survey_link import SurveyLink
from app.models.schema.types import SubmissionSessionId, SurveyId, SurveyKeyVersionId, SurveyLinkId, Timestamp


@dataclass(frozen=True, slots=True)
class StartContext:
    """What a session start reads in one statement. Everything after survey is
    outer-joined, so missing parts reach the service's own checks."""

    survey: Survey
    # The version access was granted for, unless deleted, read without its document:
    version: SurveyVersion | None
    # that document as its stored JSON text, which a start both validates and sends.
    content_json: str | None
    # The survey's default store, only while active.
    store: ResponseStore | None
    # The survey's one unretired key.
    key: SurveyKeyVersion | None
    subject: ProjectSubject | None


# flowcheck: ignore[FF-C-004] one plain read of everything a start needs, each part joined on the token's ids
async def get_start_context(session: AsyncSession, access: SurveyAccessClaims) -> StartContext | None:
    """The survey, version, active store, active key and subject the access
    token names, in one statement. The active-key unique index makes the key
    join at most one row."""
    statement = (
        select(Survey, SurveyVersion, document_json(SurveyVersion.content).label("content_json"), ResponseStore, SurveyKeyVersion, ProjectSubject)
        .options(defer(SurveyVersion.content, raiseload=True))
        .outerjoin(
            SurveyVersion,
            (SurveyVersion.survey_id == Survey.id) & (SurveyVersion.id == access.version_id) & SurveyVersion.deleted_at.is_(None),
        )
        .outerjoin(
            ResponseStore,
            (ResponseStore.id == Survey.default_response_store_id)
            & (ResponseStore.project_id == Survey.project_id)
            & ResponseStore.is_active.is_(True),
        )
        .outerjoin(SurveyKeyVersion, (SurveyKeyVersion.survey_id == Survey.id) & SurveyKeyVersion.retired_at.is_(None))
        .outerjoin(ProjectSubject, (ProjectSubject.project_id == Survey.project_id) & (ProjectSubject.id == access.subject_id))
        .where(Survey.project_id == access.project_id, Survey.id == access.survey_id)
    )
    row = (await session.execute(statement)).one_or_none()
    if row is None:
        return None
    return StartContext(
        survey=row.Survey,
        version=row.SurveyVersion,
        content_json=row.content_json,
        store=row.ResponseStore,
        key=row.SurveyKeyVersion,
        subject=row.ProjectSubject,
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


async def create_session(session: AsyncSession, record: SubmissionSession) -> None:
    session.add(record)
    await session.flush()


async def consume_link(session: AsyncSession, link_id: SurveyLinkId) -> SurveyLinkId | None:
    """Claim a single-use link. None when it was already used. A concurrent
    claim waits for this row and then finds used_at set."""
    return await session.scalar(
        update(SurveyLink).where(SurveyLink.id == link_id, SurveyLink.used_at.is_(None)).values(used_at=func.now()).returning(SurveyLink.id)
    )


async def lock_completion(session: AsyncSession, token_hash: str) -> Row | None:
    """The session the completion credential names, locked, with its survey key."""
    return (
        await session.execute(
            select(SubmissionSession, SurveyKeyVersion)
            .join(
                SurveyKeyVersion,
                (SurveyKeyVersion.survey_id == SubmissionSession.survey_id) & (SurveyKeyVersion.version == SubmissionSession.key_version),
            )
            .where(SubmissionSession.completion_token_hash == token_hash)
            .with_for_update(of=SubmissionSession)
        )
    ).one_or_none()


async def mark_completed(session: AsyncSession, session_id: SubmissionSessionId, revision: int, completed_at: Timestamp) -> None:
    await session.execute(
        update(SubmissionSession)
        .where(SubmissionSession.id == session_id)
        .values(session_status="completed", completed_at=completed_at, completion_revision=revision)
    )
