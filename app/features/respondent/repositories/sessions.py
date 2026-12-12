"""Core session persistence; no independent transaction ownership."""

from datetime import timedelta

from sqlalchemy import Row, Select, Uuid, and_, case, func, literal, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import ColumnElement
from sqlalchemy.sql.selectable import CTE

from app.capabilities.survey_access.tokens import RECOGNITION_MAX_AGE, BindSubject, CreateSubject, IdentityPlan, ReuseSubject, SurveyAccessGrant
from app.database.integrity import constraint_errors
from app.features.respondent.errors import LinkAlreadyUsedError, SubjectChangedError, SurveyUnavailableError
from app.features.respondent.repositories.resolution import PUBLIC_KEYS
from app.models.orm import ProjectSubject, ProjectSubjectToken, ResponseStore, SubmissionSession, Survey, SurveyKeyVersion, SurveyVersion
from app.models.orm.survey_link import SurveyLink
from app.models.schema.types import SubmissionSessionId, SurveyId, SurveyKeyVersionId, Timestamp, UserId

SUBJECT_CONSTRAINTS = dict.fromkeys(
    ("fk_project_subjects_canonical_subject", "ck_project_subjects_alias_has_no_account", "uq_project_subjects_project_user"),
    SubjectChangedError,
)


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


def target_precondition(plan: IdentityPlan, current: CTE) -> tuple[ColumnElement[bool], bool]:
    """Whether the locked target still matches the plan, and whether it must
    already exist: a restarted plan finds its subject created and bound."""
    match plan.operation:
        case CreateSubject(user_id=owner):
            owned, required = current.c.user_id.is_not_distinct_from(owner), False
        case ReuseSubject(expected_owner=owner):
            owned, required = current.c.user_id.is_not_distinct_from(owner), True
        case BindSubject(user_id=owner):
            owned, required = or_(current.c.user_id.is_(None), current.c.user_id == owner), True
    target = and_(current.c.id == plan.subject_id, current.c.canonical_subject_id.is_(None), current.c.subject_code == plan.subject_code, owned)
    return target, required


def source_precondition(plan: IdentityPlan, current: CTE) -> ColumnElement[bool]:
    """Whether each locked merge source still has its expected owner, or is
    already the target's alias. The anonymous source is unowned; the
    transferred subject is the binding account's."""
    unmerged: list[ColumnElement[bool]] = []
    if plan.anonymous_source is not None:
        unmerged.append(and_(current.c.id == plan.anonymous_source, current.c.user_id.is_(None)))
    if isinstance(plan.operation, BindSubject) and plan.operation.transfer_from is not None:
        unmerged.append(and_(current.c.id == plan.operation.transfer_from, current.c.user_id == plan.operation.user_id))
    merged = and_(current.c.canonical_subject_id == plan.subject_id, current.c.user_id.is_(None))
    return and_(current.c.id.in_(plan.merge_sources), or_(and_(current.c.canonical_subject_id.is_(None), or_(*unmerged)), merged))


def identity_context(access: SurveyAccessGrant, context: CTE) -> tuple[CTE, CTE]:
    """Lock identity roots in UUID order and reject stale ownership or aliases.

    Accept a plan's final state too, so general access can start again without
    recreating its identity. SQL NULL must count as a failed precondition.
    """
    plan = access.identity
    sources = plan.merge_sources
    current = (
        select(ProjectSubject.id, ProjectSubject.user_id, ProjectSubject.canonical_subject_id, ProjectSubject.subject_code)
        .where(ProjectSubject.project_id == access.project_id, ProjectSubject.id.in_((plan.subject_id, *sources)), context.select().exists())
        .order_by(ProjectSubject.id)
        .with_for_update()
        .cte("current_subjects")
    )
    target, required = target_precondition(plan, current)
    expected = or_(target, source_precondition(plan, current)) if sources else target
    count = select(func.count()).select_from(current)
    ready = (
        select(literal(1))
        .where(
            context.select().exists(),
            count.where(expected.is_not(True)).scalar_subquery() == 0,
            count.where(current.c.id.in_(sources)).scalar_subquery() == len(sources),
            literal(not required) | select(current.c.id).where(current.c.id == plan.subject_id).exists(),
        )
        .cte("ready")
    )
    return current, ready


def create_subject(owner: UserId | None, access: SurveyAccessGrant, admitted: ColumnElement[bool]) -> CTE:
    plan = access.identity
    return (
        insert(ProjectSubject)
        .from_select(
            ["id", "project_id", "subject_code", "user_id"],
            select(literal(plan.subject_id), literal(access.project_id), literal(plan.subject_code), literal(owner, type_=Uuid)).where(admitted),
        )
        .on_conflict_do_nothing(index_elements=[ProjectSubject.id])
        .returning(ProjectSubject.id)
        .cte("created_subject")
    )


def merge_subjects(bound: UserId | None, access: SurveyAccessGrant, admitted: ColumnElement[bool]) -> CTE:
    """Bind the target to ``bound``, if given, and make the sources and their aliases its aliases."""
    plan = access.identity
    sources = plan.merge_sources
    changed: list[ColumnElement[bool]] = [ProjectSubject.id.in_(sources), ProjectSubject.canonical_subject_id.in_(sources)]
    if bound is not None:
        changed.append(ProjectSubject.id == plan.subject_id)
    return (
        update(ProjectSubject)
        .where(ProjectSubject.project_id == access.project_id, admitted, or_(*changed))
        .values(
            user_id=case((ProjectSubject.id == plan.subject_id, literal(bound, type_=Uuid)), else_=None),
            canonical_subject_id=case((ProjectSubject.id == plan.subject_id, None), else_=literal(plan.subject_id, type_=Uuid)),
        )
        .returning(ProjectSubject.id)
        .cte("changed_subjects")
    )


def recognition_changes(
    access: SurveyAccessGrant, record: SubmissionSession, admitted: ColumnElement[bool], recognition_hash: str | None
) -> list[CTE]:
    rotation = access.identity.recognition
    if rotation is None:
        return []
    effects = []
    if rotation.revoke_token_hash is not None:
        effects.append(
            update(ProjectSubjectToken)
            .where(ProjectSubjectToken.token_hash == rotation.revoke_token_hash, admitted)
            .values(revoked_at=func.now())
            .returning(ProjectSubjectToken.id)
            .cte("revoked_recognition")
        )
    effects.append(
        insert(ProjectSubjectToken)
        .from_select(
            ["project_subject_id", "token_hash", "expires_at"],
            select(literal(access.subject_id), literal(recognition_hash), literal(record.started_at + timedelta(seconds=RECOGNITION_MAX_AGE))).where(
                admitted
            ),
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
    bound = None
    match plan.operation:
        case CreateSubject(user_id=owner):
            created = create_subject(owner, access, admitted)
            effects.append(created)
            admitted = and_(admitted, or_(created.select().exists(), select(current.c.id).where(current.c.id == plan.subject_id).exists()))
        case BindSubject(user_id=owner):
            bound = owner
        case ReuseSubject():
            pass
    if bound is not None or plan.merge_sources:
        effects.append(merge_subjects(bound, access, admitted))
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
    with constraint_errors(SUBJECT_CONSTRAINTS):
        result = (await session.execute(start_statement(access, record, recognition_hash))).one()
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
