"""Project-scoped subjects and enrolled participants."""

from typing import Any

from asyncpg import Connection

from app.database.integrity import constraint_errors
from app.features.subjects.errors import SubjectCodeConflictError
from app.features.subjects.schemas import ParticipantResponse, SubjectResponse
from app.helpers import require
from app.models.schema.enums import CanonicalSubjectFilter
from app.models.schema.types import ProjectId, SubjectId

SUBJECT_CONSTRAINTS = {"uq_project_subjects_project_subject_code": SubjectCodeConflictError}


def pattern(search: str | None) -> str | None:
    return None if search is None else f"%{search}%"


_SUBJECT_COLUMNS = "id, subject_code, name, contact_email, user_id, enrolled_at, canonical_subject_id, created_at"
_SUBJECT_FILTER = """
    FROM project_subjects WHERE project_id = $1
    AND ($2::text = 'all' OR (canonical_subject_id IS NULL) = ($2 = 'canonical'))
    AND ($3::boolean IS NULL OR (enrolled_at IS NOT NULL) = $3)
    AND ($4::text IS NULL OR subject_code ILIKE $4 OR contact_email ILIKE $4)
"""
_LIST_SUBJECTS = "SELECT " + _SUBJECT_COLUMNS + ", count(*) OVER () AS total " + _SUBJECT_FILTER + " ORDER BY created_at DESC, id OFFSET $5 LIMIT $6"
_COUNT_SUBJECTS = "SELECT count(*) " + _SUBJECT_FILTER


async def list_subjects(
    conn: Connection,
    project_id: ProjectId,
    canonical: CanonicalSubjectFilter,
    is_participant: bool | None,
    search: str | None,
    offset: int,
    limit: int,
) -> tuple[list[SubjectResponse], int | None]:
    rows = await conn.fetch(_LIST_SUBJECTS, project_id, canonical, is_participant, pattern(search), offset, limit)
    return [SubjectResponse(*row[:-1]) for row in rows], rows[0]["total"] if rows else None


async def count_subjects(
    conn: Connection, project_id: ProjectId, canonical: CanonicalSubjectFilter, is_participant: bool | None, search: str | None
) -> int:
    return await conn.fetchval(_COUNT_SUBJECTS, project_id, canonical, is_participant, pattern(search)) or 0


_GET_SUBJECT = "SELECT " + _SUBJECT_COLUMNS + " FROM project_subjects WHERE project_id = $1 AND id = $2"  # noqa: S608 - fixed SQL fragments


async def get_subject(conn: Connection, project_id: ProjectId, subject_id: SubjectId) -> SubjectResponse | None:
    row = await conn.fetchrow(_GET_SUBJECT, project_id, subject_id)
    return None if row is None else SubjectResponse(**row)


# Presence flags distinguish omitted fields from explicit nulls.
_UPDATE_SUBJECT = (
    """
    UPDATE project_subjects SET subject_code = coalesce($3, subject_code),
        name = CASE WHEN $4 THEN $5 ELSE name END,
        contact_email = CASE WHEN $6 THEN $7 ELSE contact_email END,
        user_id = CASE WHEN $8 THEN $9 ELSE user_id END,
        canonical_subject_id = CASE WHEN $10 THEN $11 ELSE canonical_subject_id END
    WHERE project_id = $1 AND id = $2 RETURNING
"""  # noqa: S608 - fixed SQL fragments
    + _SUBJECT_COLUMNS
)


async def update_subject(conn: Connection, project_id: ProjectId, subject_id: SubjectId, columns: dict[str, Any]) -> SubjectResponse | None:
    with constraint_errors(SUBJECT_CONSTRAINTS):
        row = await conn.fetchrow(
            _UPDATE_SUBJECT,
            project_id,
            subject_id,
            columns.get("subject_code"),
            "name" in columns,
            columns.get("name"),
            "contact_email" in columns,
            columns.get("contact_email"),
            "user_id" in columns,
            columns.get("user_id"),
            "canonical_subject_id" in columns,
            columns.get("canonical_subject_id"),
        )
    return None if row is None else SubjectResponse(**row)


_PARTICIPANT_COLUMNS = "id, subject_code, name, contact_email AS email, enrolled_at, created_at"
_PARTICIPANT_FILTER = """
    FROM project_subjects WHERE project_id = $1 AND enrolled_at IS NOT NULL
    AND ($2::text IS NULL OR subject_code ILIKE $2 OR contact_email ILIKE $2)
"""
_LIST_PARTICIPANTS = (
    "SELECT " + _PARTICIPANT_COLUMNS + ", count(*) OVER () AS total " + _PARTICIPANT_FILTER + " ORDER BY enrolled_at DESC, id OFFSET $3 LIMIT $4"
)
_COUNT_PARTICIPANTS = "SELECT count(*) " + _PARTICIPANT_FILTER


async def list_participants(
    conn: Connection, project_id: ProjectId, search: str | None, offset: int, limit: int
) -> tuple[list[ParticipantResponse], int | None]:
    rows = await conn.fetch(_LIST_PARTICIPANTS, project_id, pattern(search), offset, limit)
    return [ParticipantResponse(*row[:-1]) for row in rows], rows[0]["total"] if rows else None


async def count_participants(conn: Connection, project_id: ProjectId, search: str | None) -> int:
    return await conn.fetchval(_COUNT_PARTICIPANTS, project_id, pattern(search)) or 0


_INSERT_PARTICIPANT = (
    """
    INSERT INTO project_subjects (project_id, subject_code, name, contact_email, enrolled_at)
    VALUES ($1, $2, $3, $4, now()) RETURNING
"""  # noqa: S608 - fixed SQL fragments
    + _PARTICIPANT_COLUMNS
)


async def insert_participant(conn: Connection, project_id: ProjectId, columns: dict[str, Any]) -> ParticipantResponse:
    with constraint_errors(SUBJECT_CONSTRAINTS):
        row = await conn.fetchrow(_INSERT_PARTICIPANT, project_id, columns["subject_code"], columns["name"], columns["contact_email"])
    return ParticipantResponse(**require(row, RuntimeError))


_UPDATE_PARTICIPANT = (
    """
    UPDATE project_subjects SET subject_code = coalesce($3, subject_code),
        name = CASE WHEN $4 THEN $5 ELSE name END, contact_email = coalesce($6, contact_email)
    WHERE project_id = $1 AND id = $2 AND enrolled_at IS NOT NULL RETURNING
"""  # noqa: S608 - fixed SQL fragments
    + _PARTICIPANT_COLUMNS
)


async def update_participant(conn: Connection, project_id: ProjectId, subject_id: SubjectId, columns: dict[str, Any]) -> ParticipantResponse | None:
    with constraint_errors(SUBJECT_CONSTRAINTS):
        row = await conn.fetchrow(
            _UPDATE_PARTICIPANT,
            project_id,
            subject_id,
            columns.get("subject_code"),
            "name" in columns,
            columns.get("name"),
            columns.get("contact_email"),
        )
    return None if row is None else ParticipantResponse(**row)


_UNENROL = """
    UPDATE project_subjects SET enrolled_at = NULL
    WHERE project_id = $1 AND id = $2 AND enrolled_at IS NOT NULL RETURNING id
"""


async def unenrol(conn: Connection, project_id: ProjectId, subject_id: SubjectId) -> bool:
    return await conn.fetchval(_UNENROL, project_id, subject_id) is not None
