"""Survey links and the reachability of their assigned subjects."""

from secrets import token_urlsafe
from typing import Any

import msgspec
from asyncpg import Connection

from app.database.integrity import constraint_errors
from app.features.surveys.errors import LinkInUseError, SubjectNotFoundError
from app.features.surveys.schemas import CreateLinkRequest
from app.helpers import require
from app.models.schema.enums import SurveyLinkAssignmentSource
from app.models.schema.types import Email, ProjectId, SubjectId, SurveyId, SurveyLinkId, SurveyLinkName, Timestamp, UserId

CONSTRAINT_ERRORS = {"fk_survey_links_assigned_subject_same_project": SubjectNotFoundError}


class Link(msgspec.Struct, frozen=True):
    id: SurveyLinkId
    project_id: ProjectId
    survey_id: SurveyId
    name: SurveyLinkName
    is_active: bool
    require_authentication: bool
    assignment_source: SurveyLinkAssignmentSource
    assigned_subject_id: SubjectId | None
    expires_at: Timestamp | None
    completion_count: int
    emailed_at: Timestamp | None
    created_at: Timestamp
    assigned_subject_email: Email | None
    assigned_subject_user_id: UserId | None


class EmailedLink(Link, frozen=True):
    code: str
    survey_title: str


# Read the assignment from the changed row, including when a patch replaces it.
_FIELDS = """
    l.id, l.project_id, l.survey_id, l.name, l.is_active, l.require_authentication,
    l.assignment_source, l.assigned_subject_id, l.expires_at, l.completion_count, l.emailed_at, l.created_at,
    p.contact_email AS assigned_subject_email, p.user_id AS assigned_subject_user_id
"""
_SUBJECT = " LEFT JOIN project_subjects p ON p.project_id = l.project_id AND p.id = l.assigned_subject_id"
_LIST_LINKS = f"""
    SELECT {_FIELDS} FROM survey_links l{_SUBJECT}
    WHERE l.project_id = $1 AND l.survey_id = $2 ORDER BY l.created_at, l.id
"""  # noqa: S608 - fixed SQL fragments


async def list_links(conn: Connection, project_id: ProjectId, survey_id: SurveyId) -> list[Link]:
    return [Link(**row) for row in await conn.fetch(_LIST_LINKS, project_id, survey_id)]


_GET_CODE = "SELECT code FROM survey_links WHERE project_id = $1 AND survey_id = $2 AND id = $3"


async def get_code(conn: Connection, project_id: ProjectId, survey_id: SurveyId, link_id: SurveyLinkId) -> str | None:
    return await conn.fetchval(_GET_CODE, project_id, survey_id, link_id)


_CHANGED = " RETURNING *) SELECT " + _FIELDS + " FROM changed l" + _SUBJECT  # noqa: S608 - fixed SQL fragments
_INSERT_LINK = (
    """
    WITH changed AS (
        INSERT INTO survey_links (project_id, survey_id, name, require_authentication, assignment_source, assigned_subject_id, expires_at, code)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
"""  # noqa: S608 - fixed SQL fragments
    + _CHANGED
)


async def insert_link(conn: Connection, project_id: ProjectId, survey_id: SurveyId, data: CreateLinkRequest) -> Link:
    with constraint_errors(CONSTRAINT_ERRORS):
        row = await conn.fetchrow(
            _INSERT_LINK,
            project_id,
            survey_id,
            data.name,
            data.require_authentication,
            data.assignment_source,
            data.assigned_subject_id,
            data.expires_at,
            token_urlsafe(16),
        )
    return Link(**require(row, RuntimeError))


_LINK_EXISTS = "SELECT EXISTS (SELECT FROM survey_links WHERE project_id = $1 AND survey_id = $2 AND id = $3)"
_UPDATE_LINK = (
    """
    WITH changed AS (
        UPDATE survey_links SET name = coalesce($4, name), is_active = coalesce($5, is_active),
            require_authentication = coalesce($6, require_authentication), assignment_source = coalesce($7, assignment_source),
            assigned_subject_id = CASE WHEN $8 THEN $9 ELSE assigned_subject_id END,
            expires_at = CASE WHEN $10 THEN $11 ELSE expires_at END,
            code = CASE WHEN ($8 AND assigned_subject_id IS DISTINCT FROM $9)
                          OR require_authentication <> $6
                        THEN $12 ELSE code END
        WHERE project_id = $1 AND survey_id = $2 AND id = $3
          AND (NOT $8 OR assigned_subject_id IS NOT DISTINCT FROM $9 OR
               (completion_count = 0 AND NOT EXISTS (SELECT FROM submission_sessions WHERE link_id = $3)))
"""  # noqa: S608 - fixed SQL fragments
    + _CHANGED
)


async def update_link(conn: Connection, project_id: ProjectId, survey_id: SurveyId, link_id: SurveyLinkId, columns: dict[str, Any]) -> Link | None:
    scope = (project_id, survey_id, link_id)
    with constraint_errors(CONSTRAINT_ERRORS):
        row = await conn.fetchrow(
            _UPDATE_LINK,
            *scope,
            columns.get("name"),
            columns.get("is_active"),
            columns.get("require_authentication"),
            columns.get("assignment_source"),
            "assigned_subject_id" in columns,
            columns.get("assigned_subject_id"),
            "expires_at" in columns,
            columns.get("expires_at"),
            token_urlsafe(16),
        )
    if row is None and "assigned_subject_id" in columns and await conn.fetchval(_LINK_EXISTS, *scope):
        raise LinkInUseError
    return None if row is None else Link(**row)


_MARK_EMAILED = (
    """
    WITH changed AS (
        UPDATE survey_links SET emailed_at = now() WHERE project_id = $1 AND survey_id = $2 AND id = $3
"""  # noqa: S608 - fixed SQL fragments
    + " RETURNING *) SELECT l.code, coalesce(v.content ->> 'title', s.title) AS survey_title, "
    + _FIELDS
    + " FROM changed l"
    + _SUBJECT
    + """
    JOIN surveys s ON s.id = l.survey_id
    LEFT JOIN survey_versions v ON v.survey_id = s.id AND v.id = s.published_version_id
"""
)


async def mark_emailed(conn: Connection, project_id: ProjectId, survey_id: SurveyId, link_id: SurveyLinkId) -> EmailedLink | None:
    row = await conn.fetchrow(_MARK_EMAILED, project_id, survey_id, link_id)
    return None if row is None else EmailedLink(**row)


_DELETE_LINK = "DELETE FROM survey_links WHERE project_id = $1 AND survey_id = $2 AND id = $3 RETURNING id"


async def delete_link(conn: Connection, project_id: ProjectId, survey_id: SurveyId, link_id: SurveyLinkId) -> bool:
    with constraint_errors({"fk_submission_sessions_link_same_survey": LinkInUseError}):
        return await conn.fetchval(_DELETE_LINK, project_id, survey_id, link_id) is not None
