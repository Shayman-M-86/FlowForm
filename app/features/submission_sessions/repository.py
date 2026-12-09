"""Core session persistence; no independent transaction ownership."""

from dataclasses import dataclass

from sqlalchemy import false, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.capabilities.respondents.identity import Identity, identity_of
from app.capabilities.respondents.repository import with_identity
from app.features.submission_sessions.schemas import LinkTokenAccess, PublicSlugAccess
from app.models.orm import ProjectSubject, ResponseStore, SubmissionSession, Survey, SurveyKeyVersion, SurveyVersion
from app.models.orm.survey_link import SurveyLink
from app.models.schema.types import SubmissionSessionId, SurveyId, SurveyKeyVersionId, SurveyLinkId, Timestamp, UserId


@dataclass(frozen=True, slots=True)
class Entry:
    """What a session start reads in one statement. Everything after survey
    is outer-joined, so missing parts reach the service's own checks."""

    survey: Survey
    # The published version.
    version: SurveyVersion | None
    link: SurveyLink | None
    # The survey's default store, only while active.
    store: ResponseStore | None
    # The survey's one unretired key.
    key: SurveyKeyVersion | None
    # The link's assigned subject, followed to its canonical subject.
    target: ProjectSubject | None
    assigned_user_id: UserId | None
    identity: Identity


async def get_entry(session: AsyncSession, user_id: UserId | None, access: PublicSlugAccess | LinkTokenAccess, token_hash: str | None) -> Entry | None:
    """Read the entry, destination, active key and identity in one statement.

    Outer joins preserve missing/inactive destinations and unpublished surveys
    for the service's existing error checks. The active-key unique index makes
    the key join at most one row, including when older versions are retained.
    """
    target = aliased(ProjectSubject, name="target")
    statement = (
        select(
            Survey,
            SurveyVersion,
            SurveyLink,
            ResponseStore,
            SurveyKeyVersion,
            target,
            func.coalesce(target.user_id, ProjectSubject.user_id).label("assigned_user_id"),
        )
        .select_from(Survey)
        .outerjoin(SurveyVersion, (SurveyVersion.survey_id == Survey.id) & (SurveyVersion.id == Survey.published_version_id))
        .outerjoin(
            SurveyLink,
            (SurveyLink.survey_id == Survey.id)
            & (SurveyLink.project_id == Survey.project_id)
            & (SurveyLink.token == access.token if isinstance(access, LinkTokenAccess) else false()),
        )
        .outerjoin(ProjectSubject, (ProjectSubject.project_id == Survey.project_id) & (ProjectSubject.id == SurveyLink.assigned_subject_id))
        .outerjoin(
            target,
            (target.project_id == ProjectSubject.project_id) & (target.id == func.coalesce(ProjectSubject.canonical_subject_id, ProjectSubject.id)),
        )
        .outerjoin(
            ResponseStore,
            (ResponseStore.id == Survey.default_response_store_id)
            & (ResponseStore.project_id == Survey.project_id)
            & ResponseStore.is_active.is_(True),
        )
        .outerjoin(SurveyKeyVersion, (SurveyKeyVersion.survey_id == Survey.id) & SurveyKeyVersion.retired_at.is_(None))
        .where(SurveyLink.token == access.token if isinstance(access, LinkTokenAccess) else Survey.public_slug == access.public_slug)
    )
    row = (await session.execute(with_identity(statement, Survey.project_id, user_id, token_hash))).one_or_none()
    if row is None:
        return None
    return Entry(
        survey=row.Survey,
        version=row.SurveyVersion,
        link=row.SurveyLink,
        store=row.ResponseStore,
        key=row.SurveyKeyVersion,
        target=row.target,
        assigned_user_id=row.assigned_user_id,
        identity=identity_of(row),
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
