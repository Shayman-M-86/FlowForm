"""Project queries and initial ownership records."""

import json

from asyncpg import Connection

from app.database.config import PLATFORM_RESPONSE_STORE
from app.database.integrity import constraint_errors
from app.features.projects.errors import ProjectHasSubmissionsError, ProjectSlugConflictError
from app.features.projects.schemas import CreateProjectRequest, ProjectResponse, UpdateProjectRequest
from app.helpers import require
from app.models.schema.enums import PermissionName
from app.models.schema.types import ProjectId, ProjectRoleId, UserId
from app.repositories.permissions import PROJECT_PERMISSIONS

PROJECT_CONSTRAINTS = {
    "uq_projects_slug": ProjectSlugConflictError,
    "submission_sessions_project_id_fkey": ProjectHasSubmissionsError,
    "fk_submission_sessions_survey_same_project": ProjectHasSubmissionsError,
    "fk_submission_sessions_version_same_survey": ProjectHasSubmissionsError,
    "fk_submission_sessions_key_version_same_survey": ProjectHasSubmissionsError,
    "fk_submission_sessions_store_same_project": ProjectHasSubmissionsError,
}


_PROJECTS = """
    SELECT p.id, p.name, p.slug, p.created_by_user_id, p.created_at FROM projects p
    JOIN project_memberships m ON m.project_id = p.id
    WHERE m.user_id = $1 AND m.status = 'active'
"""
_LIST_PROJECTS = _PROJECTS + " ORDER BY p.created_at DESC, p.id DESC"


async def list_projects(conn: Connection, user_id: UserId) -> list[ProjectResponse]:
    return [ProjectResponse(**row) for row in await conn.fetch(_LIST_PROJECTS, user_id)]


_GET_PROJECT = _PROJECTS + " AND p.id = $2"


async def get_project(conn: Connection, user_id: UserId, project_id: ProjectId) -> ProjectResponse | None:
    row = await conn.fetchrow(_GET_PROJECT, user_id, project_id)
    return None if row is None else ProjectResponse(**row)


_CREATE_PROJECT = "INSERT INTO projects (name, slug, created_by_user_id) VALUES ($1, $2, $3) RETURNING id, name, slug, created_by_user_id, created_at"


async def create_project(conn: Connection, user_id: UserId, data: CreateProjectRequest) -> ProjectResponse:
    with constraint_errors(PROJECT_CONSTRAINTS):
        row = await conn.fetchrow(_CREATE_PROJECT, data.name, data.slug, user_id)
    row = require(row, RuntimeError)
    return ProjectResponse(**row)


_UPDATE_NAME = "UPDATE projects SET name = $2 WHERE id = $1 RETURNING id, name, slug, created_by_user_id, created_at"
_UPDATE_SLUG = "UPDATE projects SET slug = $2 WHERE id = $1 RETURNING id, name, slug, created_by_user_id, created_at"
_UPDATE_BOTH = "UPDATE projects SET name = $2, slug = $3 WHERE id = $1 RETURNING id, name, slug, created_by_user_id, created_at"


async def update_project(conn: Connection, project_id: ProjectId, data: UpdateProjectRequest) -> ProjectResponse | None:
    with constraint_errors(PROJECT_CONSTRAINTS):
        if data.name is None:
            row = await conn.fetchrow(_UPDATE_SLUG, project_id, data.slug)
        elif data.slug is None:
            row = await conn.fetchrow(_UPDATE_NAME, project_id, data.name)
        else:
            row = await conn.fetchrow(_UPDATE_BOTH, project_id, data.name, data.slug)
    return None if row is None else ProjectResponse(**row)


_DELETE_PROJECT = "DELETE FROM projects WHERE id = $1 RETURNING id"


async def delete_project(conn: Connection, project_id: ProjectId) -> bool:
    with constraint_errors(PROJECT_CONSTRAINTS):
        return await conn.fetchval(_DELETE_PROJECT, project_id) is not None


_CREATE_OWNER_ROLE = "INSERT INTO project_roles (project_id, name, is_system_role) VALUES ($1, 'Owner', true) RETURNING id"


async def create_owner_role(conn: Connection, project_id: ProjectId) -> ProjectRoleId:
    return require(await conn.fetchval(_CREATE_OWNER_ROLE, project_id), RuntimeError)


_ADD_MEMBERSHIP = "INSERT INTO project_memberships (project_id, user_id, role_id) VALUES ($1, $2, $3)"


async def add_membership(conn: Connection, user_id: UserId, project_id: ProjectId, role_id: ProjectRoleId) -> None:
    await conn.execute(_ADD_MEMBERSHIP, project_id, user_id, role_id)


_STORE_REFERENCE = json.dumps(PLATFORM_RESPONSE_STORE)
_ADD_STORE = """
    INSERT INTO response_stores (project_id, name, store_type, connection_reference, created_by_user_id)
    VALUES ($1, 'Platform Primary', 'platform_postgres', $2, $3)
"""


async def add_response_store(conn: Connection, user_id: UserId, project_id: ProjectId) -> None:
    await conn.execute(_ADD_STORE, project_id, _STORE_REFERENCE, user_id)


_GET_PROJECT_PERMISSIONS = PROJECT_PERMISSIONS + " ORDER BY p.name"


async def get_project_permissions(conn: Connection, user_id: UserId, project_id: ProjectId) -> list[PermissionName]:
    return [row[0] for row in await conn.fetch(_GET_PROJECT_PERMISSIONS, user_id, project_id)]
