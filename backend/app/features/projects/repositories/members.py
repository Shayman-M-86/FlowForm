"""Project members and survey assignments. The service owns the transaction."""

import asyncpg

from app.database.integrity import constraint_errors
from app.features.projects.errors import (
    MemberNotFoundError,
    ProjectRoleNotFoundError,
    SurveyMemberNotFoundError,
    SurveyNotFoundError,
    SurveyRoleNotFoundError,
)
from app.features.projects.schemas import MemberResponse, SurveyAssignmentResponse, SurveyMemberResponse, UpdateMemberRequest
from app.models.schema.types import MembershipId, ProjectId, SurveyId, SurveyRoleId

MEMBER_CONSTRAINTS = {"fk_project_memberships_role_same_project": ProjectRoleNotFoundError}
MISSING_REFERENCE = {
    "fk_survey_membership_roles_survey_same_project": SurveyNotFoundError,
    "fk_survey_membership_roles_membership_same_project": MemberNotFoundError,
    "fk_survey_membership_roles_role_same_project": SurveyRoleNotFoundError,
}

_MEMBERS = """
    SELECT m.id, m.user_id, u.email, u.display_name, m.role_id,
           COALESCE(r.is_system_role, false) AS is_owner, m.status, m.created_at AS joined_at
    FROM project_memberships AS m
    JOIN users AS u ON u.id = m.user_id
    LEFT JOIN project_roles AS r ON r.project_id = m.project_id AND r.id = m.role_id
    WHERE m.project_id = $1
"""
_LIST_MEMBERS = _MEMBERS + " ORDER BY m.created_at, m.id"
_GET_MEMBER = _MEMBERS + " AND m.id = $2"


async def list_members(conn: asyncpg.Connection, project_id: ProjectId) -> list[MemberResponse]:
    rows = await conn.fetch(_LIST_MEMBERS, project_id)
    return [MemberResponse(**row) for row in rows]


async def get_member(conn: asyncpg.Connection, project_id: ProjectId, membership_id: MembershipId) -> MemberResponse | None:
    row = await conn.fetchrow(_GET_MEMBER, project_id, membership_id)
    return None if row is None else MemberResponse(**row)


_UPDATE_ROLE = "UPDATE project_memberships SET role_id = $3 WHERE project_id = $1 AND id = $2"
_UPDATE_STATUS = "UPDATE project_memberships SET status = $3 WHERE project_id = $1 AND id = $2"
_UPDATE_BOTH = "UPDATE project_memberships SET role_id = $3, status = $4 WHERE project_id = $1 AND id = $2"


async def update_member(conn: asyncpg.Connection, project_id: ProjectId, membership_id: MembershipId, data: UpdateMemberRequest) -> None:
    """An explicit null clears the role. An omitted field stays untouched."""
    with constraint_errors(MEMBER_CONSTRAINTS):
        if "role_id" not in data.model_fields_set:
            await conn.execute(_UPDATE_STATUS, project_id, membership_id, data.status)
        elif data.status is None:
            await conn.execute(_UPDATE_ROLE, project_id, membership_id, data.role_id)
        else:
            await conn.execute(_UPDATE_BOTH, project_id, membership_id, data.role_id, data.status)


_DELETE_MEMBER = "DELETE FROM project_memberships WHERE project_id = $1 AND id = $2 RETURNING id"


async def delete_member(conn: asyncpg.Connection, project_id: ProjectId, membership_id: MembershipId) -> bool:
    return await conn.fetchval(_DELETE_MEMBER, project_id, membership_id) is not None


_ASSIGNMENTS = """
    SELECT a.membership_id, m.user_id, u.email, u.display_name, a.role_id, a.created_at AS assigned_at
    FROM survey_membership_roles AS a
    JOIN project_memberships AS m ON m.id = a.membership_id
    JOIN users AS u ON u.id = m.user_id
    WHERE a.project_id = $1 AND a.survey_id = $2
"""
_LIST_ASSIGNMENTS = _ASSIGNMENTS + " ORDER BY a.created_at, a.membership_id"
_GET_ASSIGNMENT = _ASSIGNMENTS + " AND a.membership_id = $3"


async def list_assignments(conn: asyncpg.Connection, project_id: ProjectId, survey_id: SurveyId) -> list[SurveyMemberResponse]:
    rows = await conn.fetch(_LIST_ASSIGNMENTS, project_id, survey_id)
    return [SurveyMemberResponse(**row) for row in rows]


async def get_assignment(conn: asyncpg.Connection, project_id: ProjectId, survey_id: SurveyId, membership_id: MembershipId) -> SurveyMemberResponse:
    row = await conn.fetchrow(_GET_ASSIGNMENT, project_id, survey_id, membership_id)
    if row is None:
        raise SurveyMemberNotFoundError
    return SurveyMemberResponse(**row)


_SURVEY_EXISTS = "SELECT EXISTS (SELECT 1 FROM surveys WHERE project_id = $1 AND id = $2)"


async def survey_exists(conn: asyncpg.Connection, project_id: ProjectId, survey_id: SurveyId) -> bool:
    return bool(await conn.fetchval(_SURVEY_EXISTS, project_id, survey_id))


_SET_ROLE = """
    INSERT INTO survey_membership_roles AS a (project_id, survey_id, membership_id, role_id)
    VALUES ($1, $2, $3, $4)
    ON CONFLICT (survey_id, membership_id) DO UPDATE SET role_id = excluded.role_id
    WHERE a.project_id = excluded.project_id
    RETURNING membership_id
"""


async def set_role(conn: asyncpg.Connection, project_id: ProjectId, survey_id: SurveyId, membership_id: MembershipId, role_id: SurveyRoleId) -> None:
    with constraint_errors(MISSING_REFERENCE):
        assigned = await conn.fetchval(_SET_ROLE, project_id, survey_id, membership_id, role_id)
    if assigned is None:  # The conflicting assignment belongs to another project.
        raise SurveyNotFoundError


_REMOVE_ROLE = """
    DELETE FROM survey_membership_roles
    WHERE project_id = $1 AND survey_id = $2 AND membership_id = $3
    RETURNING membership_id
"""


async def remove_role(conn: asyncpg.Connection, project_id: ProjectId, survey_id: SurveyId, membership_id: MembershipId) -> bool:
    return await conn.fetchval(_REMOVE_ROLE, project_id, survey_id, membership_id) is not None


_LIST_PROJECT_ASSIGNMENTS = """
    SELECT survey_id, membership_id, role_id
    FROM survey_membership_roles
    WHERE project_id = $1
    ORDER BY survey_id, membership_id
"""


async def list_project_assignments(conn: asyncpg.Connection, project_id: ProjectId) -> list[SurveyAssignmentResponse]:
    rows = await conn.fetch(_LIST_PROJECT_ASSIGNMENTS, project_id)
    return [SurveyAssignmentResponse(**row) for row in rows]
