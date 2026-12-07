"""Subject queries, each scoped to the subject's project."""

from typing import Any

from sqlalchemy import Select, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.subjects.errors import SubjectCodeConflictError
from app.features.subjects.schemas import SubjectRead
from app.models.orm import ProjectSubject
from app.models.schema.enums import CanonicalSubjectFilter
from app.models.schema.types import ProjectId, SubjectId


def filtered(statement: Select, canonical: CanonicalSubjectFilter, is_participant: bool | None, search: str | None) -> Select:
    if canonical != "all":
        statement = statement.where(
            ProjectSubject.canonical_subject_id.is_(None) if canonical == "canonical" else ProjectSubject.canonical_subject_id.is_not(None)
        )
    if is_participant is not None:
        statement = statement.where(ProjectSubject.enrolled_at.is_not(None) if is_participant else ProjectSubject.enrolled_at.is_(None))
    if search is not None:
        pattern = f"%{search}%"
        statement = statement.where(or_(ProjectSubject.subject_code.ilike(pattern), ProjectSubject.contact_email.ilike(pattern)))
    return statement


async def list_subjects(
    session: AsyncSession,
    project_id: ProjectId,
    canonical: CanonicalSubjectFilter,
    is_participant: bool | None,
    search: str | None,
    offset: int,
    limit: int,
) -> tuple[list[SubjectRead], int | None]:
    """The page, and the number of matching subjects on all pages; None when the page is empty."""
    statement = (
        filtered(select(ProjectSubject, func.count().over().label("total")), canonical, is_participant, search)
        .where(ProjectSubject.project_id == project_id)
        .order_by(ProjectSubject.created_at.desc(), ProjectSubject.id)
        .offset(offset)
        .limit(limit)
    )
    rows = (await session.execute(statement)).all()
    return [SubjectRead.model_validate(row.ProjectSubject) for row in rows], rows[0].total if rows else None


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
