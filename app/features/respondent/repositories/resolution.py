"""Read-only respondent context and catalogue queries; one read per resolution."""

from asyncpg.exceptions import CheckViolationError, ForeignKeyViolationError, UniqueViolationError
from sqlalchemy import Row, Select, case, func, literal, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute, aliased, defer, load_only

from app.features.respondent.errors import SubjectChangedError
from app.models.orm import ProjectSubject, ProjectSubjectToken, Survey, SurveyKeyVersion, SurveyLink, SurveyVersion, User, document_json
from app.models.schema.types import ProjectId, Slug, SurveyLinkId, UserId

SUBJECT_RULES = {
    "fk_project_subjects_canonical_subject",
    "ck_project_subjects_alias_has_no_account",
    "uq_project_subjects_project_user",
}


# An entry reads its published document as JSON text (``content_json``) to send
# it on unparsed; the parsed ``content`` is never loaded, and touching it raises.
SENT_DOCUMENT = defer(SurveyVersion.content, raiseload=True)
# An entry reads its survey's active key for the access token, public keys
# only; touching a wrapped private key raises.
PUBLIC_KEYS = load_only(
    SurveyKeyVersion.survey_id,
    SurveyKeyVersion.version,
    SurveyKeyVersion.protocol_version,
    SurveyKeyVersion.public_key,
    SurveyKeyVersion.linkage_public_key,
    raiseload=True,
)


def with_active_key(statement: Select) -> Select:
    """Add the survey's active key version (``SurveyKeyVersion``), or None without one."""
    return (
        statement.add_columns(SurveyKeyVersion)
        .outerjoin(SurveyKeyVersion, (SurveyKeyVersion.survey_id == Survey.id) & SurveyKeyVersion.retired_at.is_(None))
        .options(PUBLIC_KEYS)
    )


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
        .outerjoin(canonical, canonical.id == subject.canonical_subject_id)
    )


def translate(error: IntegrityError) -> Exception:
    """A subject rule broken by a concurrent change, or the original error."""
    cause = error.orig.__cause__ if error.orig is not None else None
    if isinstance(cause, ForeignKeyViolationError | CheckViolationError | UniqueViolationError):
        if cause.as_dict().get("constraint_name") in SUBJECT_RULES:
            return SubjectChangedError()
    return error


async def get_entry(session: AsyncSession, user_id: UserId | None, link_id: SurveyLinkId, token_hash: str | None) -> Row | None:
    """The invitation's link, read by its key, with its survey, published
    version and active key, its assigned subject and that subject's canonical
    subject (``target``), the caller's account email, and the account and
    browser identity in the link's project."""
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
        .join(Survey, Survey.id == SurveyLink.survey_id)
        .outerjoin(SurveyVersion, SurveyVersion.id == Survey.published_version_id)
        .outerjoin(assigned, assigned.id == SurveyLink.assigned_subject_id)
        .outerjoin(target, target.id == func.coalesce(assigned.canonical_subject_id, assigned.id))
        .where(SurveyLink.id == link_id)
    )
    statement = with_active_key(statement)
    return (await session.execute(with_identity(user_id, SurveyLink.project_id, statement, token_hash))).one_or_none()


async def get_public_entry(session: AsyncSession, user_id: UserId | None, public_slug: Slug, token_hash: str | None) -> Row | None:
    """The public survey named by its slug, with its published version and
    active key, and the account and browser identity in its project."""
    statement = (
        select(Survey, SurveyVersion, document_json(SurveyVersion.content).label("content_json"))
        .options(SENT_DOCUMENT)
        .outerjoin(SurveyVersion, SurveyVersion.id == Survey.published_version_id)
        .where(Survey.public_slug == public_slug)
    )
    statement = with_active_key(statement)
    return (await session.execute(with_identity(user_id, Survey.project_id, statement, token_hash))).one_or_none()


async def list_public(session: AsyncSession, offset: int, limit: int) -> list[Survey]:
    return list(await session.scalars(select(Survey).where(Survey.visibility == "public").order_by(Survey.id).offset(offset).limit(limit)))


async def count_public(session: AsyncSession) -> int:
    return await session.scalar(select(func.count()).select_from(Survey).where(Survey.visibility == "public")) or 0
