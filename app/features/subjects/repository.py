"""Subject queries, each scoped to the subject's project. Participant queries
read and change only the project's enrolled subjects."""

from typing import Any

from sqlalchemy import Select, func, insert, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.subjects.errors import SubjectCodeConflictError
from app.features.subjects.schemas import ParticipantResponse, SubjectResponse
from app.models.orm import ProjectSubject
from app.models.schema.enums import CanonicalSubjectFilter
from app.models.schema.responses import from_row
from app.models.schema.types import ProjectId, SubjectId

# The columns of ``ParticipantResponse``.
PARTICIPANT_COLUMNS = (
    ProjectSubject.id,
    ProjectSubject.subject_code,
    ProjectSubject.name,
    ProjectSubject.contact_email.label("email"),
    ProjectSubject.enrolled_at,
    ProjectSubject.created_at,
)


def matching(statement: Select, search: str | None) -> Select:
    """Subjects whose subject code or contact email contains ``search``."""
    if search is None:
        return statement
    pattern = f"%{search}%"
    return statement.where(or_(ProjectSubject.subject_code.ilike(pattern), ProjectSubject.contact_email.ilike(pattern)))


def filtered(statement: Select, canonical: CanonicalSubjectFilter, is_participant: bool | None, search: str | None) -> Select:
    if canonical != "all":
        statement = statement.where(
            ProjectSubject.canonical_subject_id.is_(None) if canonical == "canonical" else ProjectSubject.canonical_subject_id.is_not(None)
        )
    if is_participant is not None:
        statement = statement.where(ProjectSubject.enrolled_at.is_not(None) if is_participant else ProjectSubject.enrolled_at.is_(None))
    return matching(statement, search)


def enrolled(project_id: ProjectId):
    return (ProjectSubject.project_id == project_id, ProjectSubject.enrolled_at.is_not(None))


async def list_subjects(
    session: AsyncSession,
    project_id: ProjectId,
    canonical: CanonicalSubjectFilter,
    is_participant: bool | None,
    search: str | None,
    offset: int,
    limit: int,
) -> tuple[list[SubjectResponse], int | None]:
    """The page, and the number of matching subjects on all pages; None when the page is empty."""
    statement = (
        filtered(select(ProjectSubject, func.count().over().label("total")), canonical, is_participant, search)
        .where(ProjectSubject.project_id == project_id)
        .order_by(ProjectSubject.created_at.desc(), ProjectSubject.id)
        .offset(offset)
        .limit(limit)
    )
    rows = (await session.execute(statement)).all()
    return [from_row(SubjectResponse, row.ProjectSubject) for row in rows], rows[0].total if rows else None


async def count_subjects(
    session: AsyncSession, project_id: ProjectId, canonical: CanonicalSubjectFilter, is_participant: bool | None, search: str | None
) -> int:
    statement = filtered(select(func.count()).where(ProjectSubject.project_id == project_id), canonical, is_participant, search)
    return (await session.execute(statement)).scalar_one()


async def get_subject(session: AsyncSession, project_id: ProjectId, subject_id: SubjectId) -> ProjectSubject | None:
    return await session.scalar(select(ProjectSubject).where(ProjectSubject.project_id == project_id, ProjectSubject.id == subject_id))


async def update_subject(session: AsyncSession, project_id: ProjectId, subject_id: SubjectId, columns: dict[str, Any]) -> ProjectSubject | None:
    """The subject as changed; None when the project has no such subject."""
    try:
        return await session.scalar(
            update(ProjectSubject)
            .where(ProjectSubject.project_id == project_id, ProjectSubject.id == subject_id)
            .values(columns)
            .returning(ProjectSubject)
            .execution_options(populate_existing=True)
        )
    except IntegrityError as error:
        raise SubjectCodeConflictError from error


async def list_participants(
    session: AsyncSession, project_id: ProjectId, search: str | None, offset: int, limit: int
) -> tuple[list[ParticipantResponse], int | None]:
    """The page, and the number of matching participants on all pages; None when the page is empty."""
    statement = (
        matching(select(*PARTICIPANT_COLUMNS, func.count().over().label("total")).where(*enrolled(project_id)), search)
        .order_by(ProjectSubject.enrolled_at.desc(), ProjectSubject.id)
        .offset(offset)
        .limit(limit)
    )
    rows = (await session.execute(statement)).all()
    return [from_row(ParticipantResponse, row) for row in rows], rows[0].total if rows else None


async def count_participants(session: AsyncSession, project_id: ProjectId, search: str | None) -> int:
    return (await session.execute(matching(select(func.count()).where(*enrolled(project_id)), search))).scalar_one()


async def insert_participant(session: AsyncSession, project_id: ProjectId, columns: dict[str, Any]) -> ParticipantResponse:
    """A subject enrolled now."""
    try:
        row = (
            await session.execute(
                insert(ProjectSubject).values(project_id=project_id, enrolled_at=func.now(), **columns).returning(*PARTICIPANT_COLUMNS)
            )
        ).one()
    except IntegrityError as error:
        raise SubjectCodeConflictError from error
    return from_row(ParticipantResponse, row)


async def update_participant(
    session: AsyncSession, project_id: ProjectId, subject_id: SubjectId, columns: dict[str, Any]
) -> ParticipantResponse | None:
    """The participant as changed; None when the project has no such participant."""
    try:
        row = (
            await session.execute(
                update(ProjectSubject).where(*enrolled(project_id), ProjectSubject.id == subject_id).values(columns).returning(*PARTICIPANT_COLUMNS)
            )
        ).one_or_none()
    except IntegrityError as error:
        raise SubjectCodeConflictError from error
    return None if row is None else from_row(ParticipantResponse, row)


async def unenrol(session: AsyncSession, project_id: ProjectId, subject_id: SubjectId) -> bool:
    """Whether the project had the participant. The subject stays."""
    unenrolled = await session.scalar(
        update(ProjectSubject).where(*enrolled(project_id), ProjectSubject.id == subject_id).values(enrolled_at=None).returning(ProjectSubject.id)
    )
    return unenrolled is not None
