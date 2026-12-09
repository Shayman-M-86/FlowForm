"""Core-database queries for respondent resolution, account binding, browser
recognition and the public survey catalogue.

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
from sqlalchemy.orm import InstrumentedAttribute, aliased, defer

from app.features.respondent.errors import SubjectChangedError
from app.features.respondent.schemas import Recognition
from app.models.orm import ProjectSubject, ProjectSubjectToken, Survey, SurveyLink, SurveyVersion, User, document_json
from app.models.schema.types import ProjectId, Slug, SubjectCode, SubjectId, SurveyId, SurveyLinkId, Timestamp, UserId

SUBJECT_RULES = {
    "fk_project_subjects_canonical_subject",
    "ck_project_subjects_alias_has_no_account",
    "uq_project_subjects_project_user",
}


# An entry reads its published document as JSON text (``content_json``) to send
# it on unparsed; the parsed ``content`` is never loaded, and touching it raises.
SENT_DOCUMENT = defer(SurveyVersion.content, raiseload=True)


def with_identity(user_id: UserId | None, project_id: InstrumentedAttribute[ProjectId], statement: Select, token_hash: str | None) -> Select:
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


def translate(error: IntegrityError) -> Exception:
    """A subject rule broken by a concurrent change, or the original error."""
    cause = error.orig.__cause__ if error.orig is not None else None
    if isinstance(cause, ForeignKeyViolationError | CheckViolationError | UniqueViolationError):
        if cause.as_dict().get("constraint_name") in SUBJECT_RULES:
            return SubjectChangedError()
    return error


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


async def get_entry(
    session: AsyncSession, user_id: UserId | None, project_id: ProjectId, survey_id: SurveyId, link_id: SurveyLinkId, token_hash: str | None
) -> Row | None:
    """The invitation's link, read by its key, with its survey and published version, its assigned subject and
    that subject's canonical subject (``target``), the caller's account email,
    and the account and browser identity in the link's project."""
    assigned = aliased(ProjectSubject, name="assigned")
    target = aliased(ProjectSubject, name="target")
    statement = (
        select(
            SurveyLink,
            Survey,
            SurveyVersion,
            document_json(SurveyVersion.content).label("content_json"),
            assigned,
            target,
            select(User.email).where(User.id == user_id).scalar_subquery().label("account_email"),
        )
        .options(SENT_DOCUMENT)
        .join(Survey, (Survey.project_id == SurveyLink.project_id) & (Survey.id == SurveyLink.survey_id))
        .outerjoin(SurveyVersion, (SurveyVersion.survey_id == Survey.id) & (SurveyVersion.id == Survey.published_version_id))
        .outerjoin(assigned, (assigned.project_id == SurveyLink.project_id) & (assigned.id == SurveyLink.assigned_subject_id))
        .outerjoin(target, (target.project_id == assigned.project_id) & (target.id == func.coalesce(assigned.canonical_subject_id, assigned.id)))
        .where(SurveyLink.project_id == project_id, SurveyLink.survey_id == survey_id, SurveyLink.id == link_id)
    )
    return (await session.execute(with_identity(user_id, SurveyLink.project_id, statement, token_hash))).one_or_none()


async def get_public_entry(session: AsyncSession, user_id: UserId | None, public_slug: Slug, token_hash: str | None) -> Row | None:
    """The public survey named by its slug, with its published version and the
    account and browser identity in its project."""
    statement = (
        select(Survey, SurveyVersion, document_json(SurveyVersion.content).label("content_json"))
        .options(SENT_DOCUMENT)
        .outerjoin(SurveyVersion, (SurveyVersion.survey_id == Survey.id) & (SurveyVersion.id == Survey.published_version_id))
        .where(Survey.public_slug == public_slug)
    )
    return (await session.execute(with_identity(user_id, Survey.project_id, statement, token_hash))).one_or_none()


async def list_public(session: AsyncSession, offset: int, limit: int) -> list[Survey]:
    return list(await session.scalars(select(Survey).where(Survey.visibility == "public").order_by(Survey.id).offset(offset).limit(limit)))


async def count_public(session: AsyncSession) -> int:
    return await session.scalar(select(func.count()).select_from(Survey).where(Survey.visibility == "public")) or 0
