"""Core session persistence; no independent transaction ownership."""

from secrets import token_urlsafe
from uuid import uuid4

from sqlalchemy import Row, Select, Uuid, func, literal, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.selectable import CTE

from app.capabilities.survey_access.tokens import SurveyAccessGrant
from app.database.integrity import constraint_errors
from app.features.respondent.errors import LinkAlreadyUsedError, SubjectChangedError, SurveyUnavailableError
from app.features.respondent.repositories.resolution import PUBLIC_KEYS
from app.models.orm import ProjectSubject, ResponseStore, SubmissionSession, Survey, SurveyKeyVersion, SurveyVersion
from app.models.orm.survey_link import SurveyLink
from app.models.schema.types import SurveyId, SurveyKeyVersionId, Timestamp


async def get_public_keys(session: AsyncSession, survey_id: SurveyId, version: SurveyKeyVersionId) -> SurveyKeyVersion | None:
    """The key version the access token names, public keys only, for a cache
    miss. Retired versions are still returned: the token pinned this one."""
    return await session.scalar(
        select(SurveyKeyVersion).options(PUBLIC_KEYS).where(SurveyKeyVersion.survey_id == survey_id, SurveyKeyVersion.version == version)
    )


def start_destination(access: SurveyAccessGrant) -> Select:
    """Current version and destination, held stable through the atomic write."""
    return (
        select(ResponseStore.id)
        .select_from(Survey)
        .join(SurveyVersion, (SurveyVersion.id == access.version_id) & (SurveyVersion.survey_id == Survey.id))
        .join(ResponseStore, (ResponseStore.id == access.response_store_id) & (ResponseStore.id == Survey.default_response_store_id))
        .where(
            Survey.id == access.survey_id,
            Survey.project_id == access.project_id,
            SurveyVersion.deleted_at.is_(None),
            ResponseStore.is_active.is_(True),
            ResponseStore.connection_reference == {"bind_key": "response"},
        )
    )


def start_context(access: SurveyAccessGrant) -> CTE:
    """Lock the survey, destination and any link used for this attempt."""
    statement = start_destination(access)
    if access.link_id is None:
        statement = statement.where(Survey.visibility == "general")
    else:
        statement = statement.join(SurveyLink, SurveyLink.survey_id == Survey.id).where(
            SurveyLink.id == access.link_id,
            SurveyLink.is_active,
            or_(SurveyLink.expires_at.is_(None), SurveyLink.expires_at > func.now()),
            SurveyLink.require_authentication == (access.user_id is not None),
            SurveyLink.assigned_subject_id.is_not_distinct_from(access.assigned_subject_id),
            or_(SurveyLink.assigned_subject_id.is_(None), SurveyLink.completion_count == 0),
        )
    return statement.with_for_update(read=True).cte("context")


def start_subject(access: SurveyAccessGrant, context: CTE) -> CTE:
    available = context.select().exists()
    if access.assigned_subject_id is not None:
        subject = select(ProjectSubject.id, ProjectSubject.subject_code).where(
            available, ProjectSubject.project_id == access.project_id, ProjectSubject.id == access.assigned_subject_id
        )
        if access.user_id is not None:
            subject = subject.where(ProjectSubject.user_id == access.user_id)
        return subject.with_for_update(read=True).cte("subject")

    create = insert(ProjectSubject).from_select(
        ["id", "project_id", "subject_code", "user_id"],
        select(literal(uuid4()), literal(access.project_id), literal(token_urlsafe(12)), literal(access.user_id, type_=Uuid)).where(available),
    )
    if access.user_id is not None:
        create = create.on_conflict_do_update(constraint="uq_project_subjects_project_user", set_={"user_id": create.excluded.user_id})
    return create.returning(ProjectSubject.id, ProjectSubject.subject_code).cte("subject")


async def create_session(session: AsyncSession, access: SurveyAccessGrant, record: SubmissionSession) -> str:
    context = start_context(access)
    subject = start_subject(access, context)
    columns = SubmissionSession.__table__.columns
    values = [subject.c.id if col.key == "project_subject_id" else literal(getattr(record, col.key), type_=col.type) for col in columns]
    started = insert(SubmissionSession).from_select(columns.keys(), select(*values)).cte("started")
    statement = select(context.select().exists().label("available"), select(subject.c.subject_code).scalar_subquery().label("code"))
    result = (await session.execute(statement.add_cte(started))).one()
    if not result.available:
        raise SurveyUnavailableError
    if result.code is None:
        raise SubjectChangedError
    return result.code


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


async def mark_completed(session: AsyncSession, record: SubmissionSession, revision: int, completed_at: Timestamp) -> None:
    if record.link_id is not None:
        with constraint_errors({"ck_survey_links_completions": LinkAlreadyUsedError}):
            await session.execute(update(SurveyLink).where(SurveyLink.id == record.link_id).values(completion_count=SurveyLink.completion_count + 1))
    await session.execute(
        update(SubmissionSession)
        .where(SubmissionSession.id == record.id)
        .values(session_status="completed", completed_at=completed_at, completion_revision=revision)
    )
