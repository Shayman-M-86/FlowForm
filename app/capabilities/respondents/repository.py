"""Core-database queries for respondent links, account binding and recognition.

Nothing here takes a lock. Concurrent changes to the same subjects are refused
by project_subjects' constraints: one-hop aliases, no account on an alias, one
subject per account. They are also refused by attach_account's check that the
subject still has no account. Each refusal is a SubjectChangedError, and the
transaction rolls back.
"""

from asyncpg.exceptions import CheckViolationError, ForeignKeyViolationError, UniqueViolationError
from sqlalchemy import Row, Select, case, func, insert, literal, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute, aliased

from app.capabilities.respondents.errors import SubjectChangedError
from app.capabilities.respondents.identity import Recognition
from app.models.orm import ProjectSubject, ProjectSubjectToken, Survey, SurveyLink, SurveyVersion, User
from app.models.schema.types import ProjectId, SubjectCode, SubjectId, SurveyLinkToken, Timestamp, UserId

SUBJECT_RULES = {
    "fk_project_subjects_canonical_subject",
    "ck_project_subjects_alias_has_no_account",
    "uq_project_subjects_project_user",
}


def with_identity(statement: Select, project_id: InstrumentedAttribute[ProjectId], user_id: UserId | None, token_hash: str | None) -> Select:
    """Add account and browser identity to an entry's existing read.

    Omit unused joins for anonymous/new browsers. A token from another project
    must behave like no recognition, even when its hash exists globally.
    """
    account_subject = aliased(ProjectSubject, name="account_subject")
    if user_id is not None:
        statement = statement.add_columns(account_subject).outerjoin(
            account_subject, (account_subject.project_id == project_id) & (account_subject.user_id == user_id)
        )
    else:
        statement = statement.add_columns(literal(None).label("account_subject"))
    if token_hash is None:
        return statement.add_columns(literal(None).label("subject"), literal(None).label("canonical"), literal(None).label("token_hash"))
    subject = aliased(ProjectSubject, name="subject")
    canonical = aliased(ProjectSubject, name="canonical")
    return (
        statement.add_columns(subject, canonical, case((subject.id.is_not(None), ProjectSubjectToken.token_hash)).label("token_hash"))
        .outerjoin(
            ProjectSubjectToken,
            (ProjectSubjectToken.token_hash == token_hash) & ProjectSubjectToken.revoked_at.is_(None) & (ProjectSubjectToken.expires_at > func.now()),
        )
        .outerjoin(subject, (subject.id == ProjectSubjectToken.project_subject_id) & (subject.project_id == project_id))
        .outerjoin(canonical, (canonical.project_id == subject.project_id) & (canonical.id == subject.canonical_subject_id))
    )


async def get_verification(session: AsyncSession, user_id: UserId, token: SurveyLinkToken, token_hash: str | None) -> Row | None:
    """Read invitation ownership, account email and browser identity together."""
    assigned = aliased(ProjectSubject, name="assigned")
    target = aliased(ProjectSubject, name="target")
    statement = (
        select(SurveyLink, assigned, target, User.email.label("account_email"))
        .select_from(SurveyLink)
        .outerjoin(assigned, (assigned.project_id == SurveyLink.project_id) & (assigned.id == SurveyLink.assigned_subject_id))
        .outerjoin(target, (target.project_id == assigned.project_id) & (target.id == func.coalesce(assigned.canonical_subject_id, assigned.id)))
        .outerjoin(User, User.id == user_id)
        .where(SurveyLink.token == token)
    )
    return (await session.execute(with_identity(statement, SurveyLink.project_id, user_id, token_hash))).one_or_none()


def translate(error: IntegrityError) -> Exception:
    """A subject rule broken by a concurrent change, or the original error."""
    cause = error.orig.__cause__ if error.orig is not None else None
    if isinstance(cause, ForeignKeyViolationError | CheckViolationError | UniqueViolationError):
        if cause.as_dict().get("constraint_name") in SUBJECT_RULES:
            return SubjectChangedError()
    return error


async def get_resolution(session: AsyncSession, token: SurveyLinkToken) -> Row | None:
    canonical = aliased(ProjectSubject)
    statement = (
        select(SurveyLink, Survey, SurveyVersion, func.coalesce(canonical.user_id, ProjectSubject.user_id).label("assigned_user_id"))
        .join(Survey, (Survey.project_id == SurveyLink.project_id) & (Survey.id == SurveyLink.survey_id))
        .outerjoin(SurveyVersion, (SurveyVersion.survey_id == Survey.id) & (SurveyVersion.id == Survey.published_version_id))
        .outerjoin(ProjectSubject, (ProjectSubject.project_id == SurveyLink.project_id) & (ProjectSubject.id == SurveyLink.assigned_subject_id))
        .outerjoin(canonical, (canonical.project_id == ProjectSubject.project_id) & (canonical.id == ProjectSubject.canonical_subject_id))
        .where(SurveyLink.token == token)
    )
    return (await session.execute(statement)).one_or_none()


async def attach_account(session: AsyncSession, user_id: UserId, subject_id: SubjectId) -> None:
    """Bind the account to a subject that still has none. A concurrent bind
    that got there first leaves no row to update, so it is not overwritten."""
    try:
        attached = await session.scalar(
            update(ProjectSubject)
            .where(ProjectSubject.id == subject_id, ProjectSubject.user_id.is_(None))
            .values(user_id=user_id)
            .returning(ProjectSubject.id)
        )
    except IntegrityError as error:
        raise translate(error) from error
    if attached is None:
        raise SubjectChangedError


async def release_account(session: AsyncSession, subject_id: SubjectId) -> None:
    """Free the subject's account, so it can merge and the account can move."""
    await session.execute(update(ProjectSubject).where(ProjectSubject.id == subject_id).values(user_id=None))


async def merge_subject(session: AsyncSession, project_id: ProjectId, source_id: SubjectId, target_id: SubjectId) -> None:
    """Preserve histories through aliases, flattening existing aliases to one hop.
    The source must hold no account. If it gains one concurrently, the merge
    is refused, so the account is never dropped."""
    try:
        await session.execute(
            update(ProjectSubject)
            .where(ProjectSubject.project_id == project_id, or_(ProjectSubject.id == source_id, ProjectSubject.canonical_subject_id == source_id))
            .values(canonical_subject_id=target_id)
        )
    except IntegrityError as error:
        raise translate(error) from error


async def get_recognition(session: AsyncSession, project_id: ProjectId, token_hash: str) -> Recognition | None:
    subject = aliased(ProjectSubject, name="subject")
    canonical = aliased(ProjectSubject, name="canonical")
    statement = (
        select(ProjectSubjectToken.token_hash, subject, canonical)
        .join(subject, subject.id == ProjectSubjectToken.project_subject_id)
        .outerjoin(canonical, (canonical.project_id == subject.project_id) & (canonical.id == subject.canonical_subject_id))
        .where(
            subject.project_id == project_id,
            ProjectSubjectToken.token_hash == token_hash,
            ProjectSubjectToken.revoked_at.is_(None),
            ProjectSubjectToken.expires_at > func.now(),
        )
    )
    row = (await session.execute(statement)).one_or_none()
    return Recognition(row.token_hash, row.subject, row.canonical) if row is not None else None


async def revoke_recognition(session: AsyncSession, token_hash: str) -> None:
    await session.execute(update(ProjectSubjectToken).where(ProjectSubjectToken.token_hash == token_hash).values(revoked_at=func.now()))


async def insert_recognition(session: AsyncSession, subject_id: SubjectId, token_hash: str, expires_at: Timestamp) -> None:
    await session.execute(insert(ProjectSubjectToken).values(project_subject_id=subject_id, token_hash=token_hash, expires_at=expires_at))


async def create_recognized_subject(
    session: AsyncSession, user_id: UserId | None, project_id: ProjectId, code: SubjectCode, token_hash: str, expires_at: Timestamp
) -> ProjectSubject:
    """Create a subject and its first browser token in one PostgreSQL statement."""
    created = insert(ProjectSubject).values(project_id=project_id, user_id=user_id, subject_code=code).returning(ProjectSubject).cte("new_subject")
    token = (
        insert(ProjectSubjectToken)
        .from_select(["project_subject_id", "token_hash", "expires_at"], select(created.c.id, literal(token_hash), literal(expires_at)))
        .cte("new_recognition")
    )
    try:
        return (await session.scalars(select(aliased(ProjectSubject, created)).add_cte(token))).one()
    except IntegrityError as error:
        raise translate(error) from error
