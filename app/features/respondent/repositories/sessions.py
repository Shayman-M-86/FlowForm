"""Core session persistence; no independent transaction ownership."""

from itertools import product
from secrets import token_urlsafe
from uuid import uuid4

from sqlalchemy import Row, Select, bindparam, func, or_, select, update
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

_GET_PUBLIC_KEYS = (
    select(SurveyKeyVersion)
    .options(PUBLIC_KEYS)
    .where(SurveyKeyVersion.survey_id == bindparam("survey_id"), SurveyKeyVersion.version == bindparam("version"))
)


async def get_public_keys(session: AsyncSession, survey_id: SurveyId, version: SurveyKeyVersionId) -> SurveyKeyVersion | None:
    """The key version the access token names, public keys only, for a cache
    miss. Retired versions are still returned: the token pinned this one."""
    return await session.scalar(_GET_PUBLIC_KEYS, {"survey_id": survey_id, "version": version})


def start_context(linked: bool, authenticated: bool) -> CTE:
    """Lock the survey, destination and any link used for this attempt: the
    current version and destination, held stable through the atomic write."""
    statement = (
        select(ResponseStore.id)
        .select_from(Survey)
        .join(SurveyVersion, (SurveyVersion.id == bindparam("version_id")) & (SurveyVersion.survey_id == Survey.id))
        .join(ResponseStore, (ResponseStore.id == bindparam("response_store_id")) & (ResponseStore.id == Survey.default_response_store_id))
        .where(
            Survey.id == bindparam("survey_id"),
            Survey.project_id == bindparam("project_id"),
            SurveyVersion.deleted_at.is_(None),
            ResponseStore.is_active.is_(True),
            ResponseStore.connection_reference == {"bind_key": "response"},
        )
    )
    if not linked:
        statement = statement.where(Survey.visibility == "general")
    else:
        statement = statement.join(SurveyLink, SurveyLink.survey_id == Survey.id).where(
            SurveyLink.id == bindparam("link_id"),
            SurveyLink.is_active,
            or_(SurveyLink.expires_at.is_(None), SurveyLink.expires_at > func.now()),
            SurveyLink.require_authentication == authenticated,
            SurveyLink.assigned_subject_id.is_not_distinct_from(bindparam("assigned_subject_id")),
            or_(SurveyLink.assigned_subject_id.is_(None), SurveyLink.completion_count == 0),
        )
    return statement.with_for_update(read=True).cte("context")


def start_subject(assigned: bool, authenticated: bool, context: CTE) -> CTE:
    """The link's assigned subject, locked, or a new subject (for an account,
    the account's existing subject in the project)."""
    available = context.select().exists()
    if assigned:
        subject = select(ProjectSubject.id, ProjectSubject.subject_code).where(
            available, ProjectSubject.project_id == bindparam("project_id"), ProjectSubject.id == bindparam("assigned_subject_id")
        )
        if authenticated:
            subject = subject.where(ProjectSubject.user_id == bindparam("user_id"))
        return subject.with_for_update(read=True).cte("subject")

    create = insert(ProjectSubject).from_select(
        ["id", "project_id", "subject_code", "user_id"],
        select(
            bindparam("new_subject_id", type_=ProjectSubject.id.type),
            bindparam("project_id", type_=ProjectSubject.project_id.type),
            bindparam("new_subject_code", type_=ProjectSubject.subject_code.type),
            bindparam("user_id", type_=ProjectSubject.user_id.type),
        ).where(available),
    )
    if authenticated:
        create = create.on_conflict_do_update(constraint="uq_project_subjects_project_user", set_={"user_id": create.excluded.user_id})
    return create.returning(ProjectSubject.id, ProjectSubject.subject_code).cte("subject")


# The session row's values are the parameters ``session_<column>``; its subject is the one the statement finds or creates.
SESSION_COLUMNS = SubmissionSession.__table__.columns


def start_session(linked: bool, assigned: bool, authenticated: bool) -> Select:
    """Whether the survey is available, and the subject's code: None when the
    subject changed. The session is inserted when both are found."""
    context = start_context(linked, authenticated)
    subject = start_subject(assigned, authenticated, context)
    values = [
        subject.c.id if column.key == "project_subject_id" else bindparam(f"session_{column.key}", type_=column.type) for column in SESSION_COLUMNS
    ]
    started = insert(SubmissionSession).from_select(SESSION_COLUMNS.keys(), select(*values)).cte("started")
    return select(context.select().exists().label("available"), select(subject.c.subject_code).scalar_subquery().label("code")).add_cte(started)


# One statement per shape, by (linked, assigned, authenticated).
_CREATE_SESSION = {shape: start_session(*shape) for shape in product((False, True), repeat=3)}


async def create_session(session: AsyncSession, access: SurveyAccessGrant, record: SubmissionSession) -> str:
    statement = _CREATE_SESSION[access.link_id is not None, access.assigned_subject_id is not None, access.user_id is not None]
    parameters = {
        "project_id": access.project_id,
        "survey_id": access.survey_id,
        "version_id": access.version_id,
        "response_store_id": access.response_store_id,
        "link_id": access.link_id,
        "assigned_subject_id": access.assigned_subject_id,
        "user_id": access.user_id,
        "new_subject_id": uuid4(),
        "new_subject_code": token_urlsafe(12),
    }
    parameters.update({f"session_{column.key}": getattr(record, column.key) for column in SESSION_COLUMNS if column.key != "project_subject_id"})
    result = (await session.execute(statement, parameters)).one()
    if not result.available:
        raise SurveyUnavailableError
    if result.code is None:
        raise SubjectChangedError
    return result.code


_LOCK_COMPLETION = (
    select(SubmissionSession, SurveyKeyVersion)
    .join(
        SurveyKeyVersion,
        (SurveyKeyVersion.survey_id == SubmissionSession.survey_id) & (SurveyKeyVersion.version == SubmissionSession.key_version),
    )
    .where(SubmissionSession.completion_token_hash == bindparam("token_hash"))
    .with_for_update(of=SubmissionSession)
)


async def lock_completion(session: AsyncSession, token_hash: str) -> Row | None:
    """The session the completion credential names, locked, with its survey key."""
    return (await session.execute(_LOCK_COMPLETION, {"token_hash": token_hash})).one_or_none()


_COMPLETE_LINK = (
    update(SurveyLink)
    .where(SurveyLink.id == bindparam("link_id"))
    .values(completion_count=SurveyLink.completion_count + 1)
    .execution_options(synchronize_session=False)
)
_COMPLETE_SESSION = (
    update(SubmissionSession)
    .where(SubmissionSession.id == bindparam("session_id"))
    .values(session_status="completed", completed_at=bindparam("completed_at"), completion_revision=bindparam("revision"))
    .execution_options(synchronize_session=False)
)


async def mark_completed(session: AsyncSession, record: SubmissionSession, revision: int, completed_at: Timestamp) -> None:
    if record.link_id is not None:
        with constraint_errors({"ck_survey_links_completions": LinkAlreadyUsedError}):
            await session.execute(_COMPLETE_LINK, {"link_id": record.link_id})
    await session.execute(_COMPLETE_SESSION, {"session_id": record.id, "revision": revision, "completed_at": completed_at})
