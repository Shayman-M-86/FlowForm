"""Subject queries, each scoped to the subject's project. Participant queries
read and change only the project's enrolled subjects."""

from typing import Any

from sqlalchemy import ColumnElement, Integer, bindparam, func, insert, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.integrity import constraint_errors
from app.features.subjects.errors import SubjectCodeConflictError
from app.features.subjects.schemas import ParticipantResponse, SubjectResponse
from app.models.orm import ProjectSubject
from app.models.schema.enums import CanonicalSubjectFilter
from app.models.schema.responses import from_row
from app.models.schema.types import ProjectId, SubjectId

SUBJECT_CONSTRAINTS = {"uq_project_subjects_project_subject_code": SubjectCodeConflictError}

# The columns of ``ParticipantResponse``.
PARTICIPANT_COLUMNS = (
    ProjectSubject.id,
    ProjectSubject.subject_code,
    ProjectSubject.name,
    ProjectSubject.contact_email.label("email"),
    ProjectSubject.enrolled_at,
    ProjectSubject.created_at,
)

# Subjects whose subject code or contact email contains the search (``pattern``, ``%search%``).
MATCHING = or_(ProjectSubject.subject_code.ilike(bindparam("pattern")), ProjectSubject.contact_email.ilike(bindparam("pattern")))
CANONICAL: dict[CanonicalSubjectFilter, ColumnElement[bool]] = {
    "canonical": ProjectSubject.canonical_subject_id.is_(None),
    "alias": ProjectSubject.canonical_subject_id.is_not(None),
}
PARTICIPANT = {True: ProjectSubject.enrolled_at.is_not(None), False: ProjectSubject.enrolled_at.is_(None)}


def filters(canonical: CanonicalSubjectFilter, is_participant: bool | None, search: str | None) -> list[ColumnElement[bool]]:
    """The subject listing's filters. Its three independent filters make 18
    statement shapes, so each call adds the conditions it uses to a
    preconstructed statement rather than holding a statement per shape."""
    conditions = []
    if canonical != "all":
        conditions.append(CANONICAL[canonical])
    if is_participant is not None:
        conditions.append(PARTICIPANT[is_participant])
    if search is not None:
        conditions.append(MATCHING)
    return conditions


def pattern(search: str | None) -> str | None:
    return None if search is None else f"%{search}%"


_LIST_SUBJECTS = (
    select(ProjectSubject, func.count().over().label("total"))
    .where(ProjectSubject.project_id == bindparam("project_id"))
    .order_by(ProjectSubject.created_at.desc(), ProjectSubject.id)
    .offset(bindparam("offset", type_=Integer))
    .limit(bindparam("limit", type_=Integer))
)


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
    # flowcheck: ignore[FF-N-002] subject listing: three independent filters make 18 shapes; prebuilt conditions are added per call
    statement = _LIST_SUBJECTS.where(*filters(canonical, is_participant, search))
    parameters = {"project_id": project_id, "pattern": pattern(search), "offset": offset, "limit": limit}
    rows = (await session.execute(statement, parameters)).all()
    return [from_row(SubjectResponse, row.ProjectSubject) for row in rows], rows[0].total if rows else None


_COUNT_SUBJECTS = select(func.count()).where(ProjectSubject.project_id == bindparam("project_id"))


async def count_subjects(
    session: AsyncSession, project_id: ProjectId, canonical: CanonicalSubjectFilter, is_participant: bool | None, search: str | None
) -> int:
    # flowcheck: ignore[FF-N-002] subject listing: three independent filters make 18 shapes; prebuilt conditions are added per call
    statement = _COUNT_SUBJECTS.where(*filters(canonical, is_participant, search))
    return (await session.execute(statement, {"project_id": project_id, "pattern": pattern(search)})).scalar_one()


_GET_SUBJECT = select(ProjectSubject).where(ProjectSubject.project_id == bindparam("project_id"), ProjectSubject.id == bindparam("subject_id"))


async def get_subject(session: AsyncSession, project_id: ProjectId, subject_id: SubjectId) -> ProjectSubject | None:
    return await session.scalar(_GET_SUBJECT, {"project_id": project_id, "subject_id": subject_id})


# Dynamic: a partial update sets only the columns the request gives, so ``.values()`` is added per call.
# ``project_id`` names a project_subjects column, so the project is ``where_project_id``.
_UPDATE_SUBJECT = (
    update(ProjectSubject)
    .where(ProjectSubject.project_id == bindparam("where_project_id"), ProjectSubject.id == bindparam("subject_id"))
    .returning(ProjectSubject)
    .execution_options(populate_existing=True, synchronize_session=False)
)


async def update_subject(session: AsyncSession, project_id: ProjectId, subject_id: SubjectId, columns: dict[str, Any]) -> ProjectSubject | None:
    """The subject as changed; None when the project has no such subject."""
    with constraint_errors(SUBJECT_CONSTRAINTS):
        # flowcheck: ignore[FF-N-002] partial update: the SET clause holds only the columns the request gives
        return await session.scalar(_UPDATE_SUBJECT.values(columns), {"where_project_id": project_id, "subject_id": subject_id})


_LIST_PARTICIPANTS = (
    select(*PARTICIPANT_COLUMNS, func.count().over().label("total"))
    .where(ProjectSubject.project_id == bindparam("project_id"), ProjectSubject.enrolled_at.is_not(None))
    .order_by(ProjectSubject.enrolled_at.desc(), ProjectSubject.id)
    .offset(bindparam("offset", type_=Integer))
    .limit(bindparam("limit", type_=Integer))
)
_SEARCH_PARTICIPANTS = _LIST_PARTICIPANTS.where(MATCHING)


async def list_participants(
    session: AsyncSession, project_id: ProjectId, search: str | None, offset: int, limit: int
) -> tuple[list[ParticipantResponse], int | None]:
    """The page, and the number of matching participants on all pages; None when the page is empty."""
    statement = _LIST_PARTICIPANTS if search is None else _SEARCH_PARTICIPANTS
    parameters = {"project_id": project_id, "pattern": pattern(search), "offset": offset, "limit": limit}
    rows = (await session.execute(statement, parameters)).all()
    return [from_row(ParticipantResponse, row) for row in rows], rows[0].total if rows else None


_COUNT_PARTICIPANTS = select(func.count()).where(ProjectSubject.project_id == bindparam("project_id"), ProjectSubject.enrolled_at.is_not(None))
_COUNT_MATCHING_PARTICIPANTS = _COUNT_PARTICIPANTS.where(MATCHING)


async def count_participants(session: AsyncSession, project_id: ProjectId, search: str | None) -> int:
    statement = _COUNT_PARTICIPANTS if search is None else _COUNT_MATCHING_PARTICIPANTS
    return (await session.execute(statement, {"project_id": project_id, "pattern": pattern(search)})).scalar_one()


# ``columns`` gives ``contact_email``, ``name`` and ``subject_code``.
_INSERT_PARTICIPANT = (
    insert(ProjectSubject)
    .values(
        project_id=bindparam("project_id"),
        enrolled_at=func.now(),
        contact_email=bindparam("contact_email"),
        name=bindparam("name"),
        subject_code=bindparam("subject_code"),
    )
    .returning(*PARTICIPANT_COLUMNS)
    .execution_options(dml_strategy="orm")
)


async def insert_participant(session: AsyncSession, project_id: ProjectId, columns: dict[str, Any]) -> ParticipantResponse:
    """A subject enrolled now."""
    with constraint_errors(SUBJECT_CONSTRAINTS):
        row = (await session.execute(_INSERT_PARTICIPANT, {"project_id": project_id, **columns})).one()
    return from_row(ParticipantResponse, row)


# Dynamic: a partial update sets only the columns the request gives, so ``.values()`` is added per call.
_UPDATE_PARTICIPANT = (
    update(ProjectSubject)
    .where(
        ProjectSubject.project_id == bindparam("where_project_id"),
        ProjectSubject.enrolled_at.is_not(None),
        ProjectSubject.id == bindparam("subject_id"),
    )
    .returning(*PARTICIPANT_COLUMNS)
    .execution_options(synchronize_session=False)
)


async def update_participant(
    session: AsyncSession, project_id: ProjectId, subject_id: SubjectId, columns: dict[str, Any]
) -> ParticipantResponse | None:
    """The participant as changed; None when the project has no such participant."""
    with constraint_errors(SUBJECT_CONSTRAINTS):
        # flowcheck: ignore[FF-N-002] partial update: the SET clause holds only the columns the request gives
        row = (await session.execute(_UPDATE_PARTICIPANT.values(columns), {"where_project_id": project_id, "subject_id": subject_id})).one_or_none()
    return None if row is None else from_row(ParticipantResponse, row)


_UNENROL = (
    update(ProjectSubject)
    .where(
        ProjectSubject.project_id == bindparam("where_project_id"),
        ProjectSubject.enrolled_at.is_not(None),
        ProjectSubject.id == bindparam("subject_id"),
    )
    .values(enrolled_at=None)
    .returning(ProjectSubject.id)
    .execution_options(synchronize_session=False)
)


async def unenrol(session: AsyncSession, project_id: ProjectId, subject_id: SubjectId) -> bool:
    """Whether the project had the participant. The subject stays."""
    return await session.scalar(_UNENROL, {"where_project_id": project_id, "subject_id": subject_id}) is not None
