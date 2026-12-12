"""Core session persistence; no independent transaction ownership."""

from datetime import timedelta

from sqlalchemy import Row, Select, Uuid, and_, case, func, literal, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import ColumnElement
from sqlalchemy.sql.selectable import CTE

from app.capabilities.survey_access.tokens import RECOGNITION_MAX_AGE, SurveyAccessGrant
from app.features.respondent.errors import LinkAlreadyUsedError, SubjectChangedError, SurveyUnavailableError
from app.features.respondent.repositories.resolution import PUBLIC_KEYS, translate
from app.models.orm import ProjectSubject, ProjectSubjectToken, ResponseStore, SubmissionSession, Survey, SurveyKeyVersion, SurveyVersion
from app.models.orm.survey_link import SurveyLink
from app.models.schema.types import SubmissionSessionId, SurveyId, SurveyKeyVersionId, Timestamp


async def get_public_keys(session: AsyncSession, survey_id: SurveyId, version: SurveyKeyVersionId) -> SurveyKeyVersion | None:
    """The key version the access token names, public keys only, for a cache
    miss. Retired versions are still returned: the token pinned this one."""
    return await session.scalar(
        select(SurveyKeyVersion).options(PUBLIC_KEYS).where(SurveyKeyVersion.survey_id == survey_id, SurveyKeyVersion.version == version)
    )


def start_context(access: SurveyAccessGrant) -> CTE:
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
        .with_for_update(read=True, of=[Survey, SurveyVersion, ResponseStore])
        .cte("context")
    )


def identity_context(access: SurveyAccessGrant, context: CTE) -> tuple[CTE, CTE]:
    """Lock identity roots in UUID order and reject stale ownership or aliases.

    Accept a plan's final state too, so general access can start again without
    recreating its identity. SQL NULL must count as a failed precondition.
    """
    plan = access.identity
    current = (
        select(ProjectSubject.id, ProjectSubject.user_id, ProjectSubject.canonical_subject_id, ProjectSubject.subject_code)
        .where(ProjectSubject.project_id == access.project_id, ProjectSubject.id.in_((access.subject_id, *plan.merge)), context.select().exists())
        .order_by(ProjectSubject.id)
        .with_for_update()
        .cte("current_subjects")
    )
    target = current.c.id == access.subject_id
    owner = current.c.user_id.is_not_distinct_from(plan.subject_user_id)
    if plan.bind:
        owner = or_(owner, current.c.user_id == access.user_id)
    expected = or_(
        and_(target, current.c.canonical_subject_id.is_(None), current.c.subject_code == plan.subject_code, owner),
        and_(
            current.c.id.in_(plan.merge),
            or_(
                and_(
                    current.c.canonical_subject_id.is_(None),
                    current.c.user_id.is_not_distinct_from(
                        case((current.c.id == plan.account_subject_id, literal(access.user_id, type_=Uuid)), else_=None)
                    ),
                ),
                and_(current.c.canonical_subject_id == access.subject_id, current.c.user_id.is_(None)),
            ),
        ),
    )
    count = select(func.count()).select_from(current)
    ready = (
        select(literal(1))
        .where(
            context.select().exists(),
            count.where(expected.is_not(True)).scalar_subquery() == 0,
            count.where(current.c.id.in_(plan.merge)).scalar_subquery() == len(plan.merge),
            literal(plan.create) | select(current.c.id).where(target).exists(),
        )
        .cte("ready")
    )
    return current, ready


def create_subject(access: SurveyAccessGrant, admitted: ColumnElement[bool]) -> CTE:
    plan = access.identity
    return (
        insert(ProjectSubject)
        .from_select(
            ["id", "project_id", "subject_code", "user_id"],
            select(
                literal(access.subject_id), literal(access.project_id), literal(plan.subject_code), literal(plan.subject_user_id, type_=Uuid)
            ).where(admitted),
        )
        .on_conflict_do_nothing(index_elements=[ProjectSubject.id])
        .returning(ProjectSubject.id)
        .cte("created_subject")
    )


def merge_subjects(access: SurveyAccessGrant, admitted: ColumnElement[bool]) -> CTE:
    plan = access.identity
    return (
        update(ProjectSubject)
        .where(
            ProjectSubject.project_id == access.project_id,
            admitted,
            or_(
                and_(literal(plan.bind), ProjectSubject.id == access.subject_id),
                ProjectSubject.id.in_(plan.merge),
                ProjectSubject.canonical_subject_id.in_(plan.merge),
            ),
        )
        .values(
            user_id=case((ProjectSubject.id == access.subject_id, literal(access.user_id, type_=Uuid)), else_=None),
            canonical_subject_id=case((ProjectSubject.id == access.subject_id, None), else_=literal(access.subject_id, type_=Uuid)),
        )
        .returning(ProjectSubject.id)
        .cte("changed_subjects")
    )


def recognition_changes(
    access: SurveyAccessGrant, record: SubmissionSession, admitted: ColumnElement[bool], recognition_hash: str | None
) -> list[CTE]:
    plan = access.identity
    effects = []
    if plan.revoke_token_hash is not None:
        effects.append(
            update(ProjectSubjectToken)
            .where(ProjectSubjectToken.token_hash == plan.revoke_token_hash, admitted)
            .values(revoked_at=func.now())
            .returning(ProjectSubjectToken.id)
            .cte("revoked_recognition")
        )
    if plan.rotate_recognition:
        effects.append(
            insert(ProjectSubjectToken)
            .from_select(
                ["project_subject_id", "token_hash", "expires_at"],
                select(
                    literal(access.subject_id), literal(recognition_hash), literal(record.started_at + timedelta(seconds=RECOGNITION_MAX_AGE))
                ).where(admitted),
            )
            .returning(ProjectSubjectToken.id)
            .cte("recognition")
        )
    return effects


def claim_link(access: SurveyAccessGrant, admitted: ColumnElement[bool]) -> ColumnElement[bool]:
    if not access.single_use:
        return admitted
    claimed = (
        update(SurveyLink)
        .where(
            SurveyLink.id == access.link_id,
            SurveyLink.survey_id == access.survey_id,
            SurveyLink.assigned_subject_id == access.assigned_subject_id,
            SurveyLink.used_at.is_(None),
            admitted,
        )
        .values(used_at=func.now())
        .returning(SurveyLink.id)
        .cte("claimed")
    )
    return and_(admitted, claimed.select().exists())


def start_statement(access: SurveyAccessGrant, record: SubmissionSession, recognition_hash: str | None) -> Select:
    """One statement: lock current dependencies, check the signed plan, then
    create/merge identities, rotate recognition, claim the link and insert.

    Every mutation is gated. A stale plan or a lost link claim returns no
    session, and the caller raises inside its transaction to roll everything
    back. A subject is updated at most once, including account transfers.
    """
    plan = access.identity
    context = start_context(access)
    current, ready = identity_context(access, context)
    admitted = claim_link(access, ready.select().exists())
    effects = []
    if plan.create:
        created = create_subject(access, admitted)
        effects.append(created)
        admitted = and_(admitted, or_(created.select().exists(), select(current.c.id).where(current.c.id == access.subject_id).exists()))
    if plan.bind or plan.merge:
        effects.append(merge_subjects(access, admitted))
    effects.extend(recognition_changes(access, record, admitted, recognition_hash))
    values = {column.key: getattr(record, column.key) for column in SubmissionSession.__table__.columns}
    inserted = (
        insert(SubmissionSession)
        .from_select(
            list(values),
            select(*(literal(value, type_=SubmissionSession.__table__.c[name].type) for name, value in values.items())).where(admitted),
        )
        .add_cte(*effects)
        .returning(SubmissionSession.id)
        .cte("started")
    )
    return select(
        context.select().exists().label("available"), ready.select().exists().label("ready"), select(inserted.c.id).scalar_subquery().label("id")
    )


async def create_session(session: AsyncSession, access: SurveyAccessGrant, record: SubmissionSession, recognition_hash: str | None) -> None:
    try:
        result = (await session.execute(start_statement(access, record, recognition_hash))).one()
    except IntegrityError as error:
        raise translate(error) from error
    if not result.available:
        raise SurveyUnavailableError
    if not result.ready:
        raise SubjectChangedError
    if result.id is None:
        raise LinkAlreadyUsedError if access.single_use else SubjectChangedError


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
