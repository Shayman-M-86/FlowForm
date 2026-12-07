"""Participant queries: the project's subjects that are enrolled, each scoped
to the project."""

from typing import Any

from sqlalchemy import Select, func, insert, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.participants.errors import SubjectCodeConflictError
from app.features.participants.schemas import ParticipantRead
from app.models.orm import ProjectSubject
from app.models.schema.types import ProjectId, SubjectId

# The columns of ``ParticipantRead``.
COLUMNS = (
    ProjectSubject.id,
    ProjectSubject.subject_code,
    ProjectSubject.name,
    ProjectSubject.contact_email.label("email"),
    ProjectSubject.enrolled_at,
    ProjectSubject.created_at,
)


def enrolled(project_id: ProjectId):
    return (ProjectSubject.project_id == project_id, ProjectSubject.enrolled_at.is_not(None))


def matching(statement: Select, search: str | None) -> Select:
    """Participants whose subject code or email contains ``search``."""
    if search is None:
        return statement
    pattern = f"%{search}%"
    return statement.where(or_(ProjectSubject.subject_code.ilike(pattern), ProjectSubject.contact_email.ilike(pattern)))


async def list_participants(
    session: AsyncSession, project_id: ProjectId, search: str | None, offset: int, limit: int
) -> tuple[list[ParticipantRead], int | None]:
    """The page, and the number of matching participants on all pages; None when the page is empty."""
    statement = (
        matching(select(*COLUMNS, func.count().over().label("total")).where(*enrolled(project_id)), search)
        .order_by(ProjectSubject.enrolled_at.desc(), ProjectSubject.id)
        .offset(offset)
        .limit(limit)
    )
    rows = (await session.execute(statement)).all()
    return [ParticipantRead.model_validate(row._mapping) for row in rows], rows[0].total if rows else None


async def count_participants(session: AsyncSession, project_id: ProjectId, search: str | None) -> int:
    return (await session.execute(matching(select(func.count()).where(*enrolled(project_id)), search))).scalar_one()


async def insert_participant(session: AsyncSession, project_id: ProjectId, columns: dict[str, Any]) -> ParticipantRead:
    """A subject enrolled now."""
    try:
        row = (
            await session.execute(insert(ProjectSubject).values(project_id=project_id, enrolled_at=func.now(), **columns).returning(*COLUMNS))
        ).one()
    except IntegrityError as error:
        raise SubjectCodeConflictError from error
    return ParticipantRead.model_validate(row._mapping)


async def update_participant(session: AsyncSession, project_id: ProjectId, subject_id: SubjectId, columns: dict[str, Any]) -> ParticipantRead | None:
    """The participant as changed; None when the project has no such participant."""
    try:
        row = (
            await session.execute(
                update(ProjectSubject).where(*enrolled(project_id), ProjectSubject.id == subject_id).values(columns).returning(*COLUMNS)
            )
        ).one_or_none()
    except IntegrityError as error:
        raise SubjectCodeConflictError from error
    return None if row is None else ParticipantRead.model_validate(row._mapping)


async def unenrol(session: AsyncSession, project_id: ProjectId, subject_id: SubjectId) -> bool:
    """Whether the project had the participant. The subject stays."""
    unenrolled = await session.scalar(
        update(ProjectSubject).where(*enrolled(project_id), ProjectSubject.id == subject_id).values(enrolled_at=None).returning(ProjectSubject.id)
    )
    return unenrolled is not None
