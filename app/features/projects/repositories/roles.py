"""Project and survey roles."""

from collections.abc import Collection

from asyncpg import Connection

from app.database.integrity import constraint_errors
from app.features.projects.errors import (
    PermissionCatalogueIncompleteError,
    ProjectRoleNameConflictError,
    ProjectRoleNotFoundError,
    SurveyRoleNameConflictError,
    SurveyRoleNotFoundError,
)
from app.features.projects.schemas import (
    CreateRoleRequest,
    CreateSurveyRoleRequest,
    RoleResponse,
    SurveyRoleResponse,
    UpdateRoleRequest,
    UpdateSurveyRoleRequest,
)
from app.helpers import require
from app.models.schema.enums import PermissionName, SurveyPermission
from app.models.schema.types import ProjectId, ProjectRoleId, SurveyRoleId

ROLE_CONSTRAINTS = {
    "uq_project_roles_project_name": ProjectRoleNameConflictError,
    "uq_survey_roles_project_id_name": SurveyRoleNameConflictError,
}


_PROJECT_ROLES = """
    SELECT id, project_id, name, description, created_at, is_system_role,
           ARRAY(SELECT p.name FROM project_role_permissions rp
                 JOIN permissions p ON p.id = rp.permission_id
                 WHERE rp.role_id = r.id ORDER BY p.name COLLATE "C") AS permissions
    FROM project_roles r WHERE project_id = $1
"""
_LIST_PROJECT_ROLES = _PROJECT_ROLES + " ORDER BY created_at, id"


async def list_project_roles(conn: Connection, project_id: ProjectId) -> list[RoleResponse]:
    return [RoleResponse(**row) for row in await conn.fetch(_LIST_PROJECT_ROLES, project_id)]


_READ_PROJECT_ROLE = _PROJECT_ROLES + " AND id = $2"


async def read_project_role(conn: Connection, project_id: ProjectId, role_id: ProjectRoleId) -> RoleResponse:
    row = await conn.fetchrow(_READ_PROJECT_ROLE, project_id, role_id)
    if row is None:
        raise ProjectRoleNotFoundError
    return RoleResponse(**row)


_IS_SYSTEM_ROLE = "SELECT is_system_role FROM project_roles WHERE project_id = $1 AND id = $2"


async def is_system_role(conn: Connection, project_id: ProjectId, role_id: ProjectRoleId) -> bool | None:
    return await conn.fetchval(_IS_SYSTEM_ROLE, project_id, role_id)


_CREATE_PROJECT_ROLE = """
    INSERT INTO project_roles (project_id, name, description) VALUES ($1, $2, $3)
    RETURNING id, project_id, name, description, created_at, is_system_role
"""


async def create_project_role(conn: Connection, project_id: ProjectId, data: CreateRoleRequest) -> RoleResponse:
    with constraint_errors(ROLE_CONSTRAINTS):
        row = await conn.fetchrow(_CREATE_PROJECT_ROLE, project_id, data.name, data.description)
    row = require(row, RuntimeError)
    return RoleResponse(**row, permissions=sorted(data.permissions))


_PROJECT_NAME = "UPDATE project_roles SET name = $3 WHERE project_id = $1 AND id = $2"
_PROJECT_DESCRIPTION = "UPDATE project_roles SET description = $3 WHERE project_id = $1 AND id = $2"
_PROJECT_BOTH = "UPDATE project_roles SET name = $3, description = $4 WHERE project_id = $1 AND id = $2"


async def update_project_role(conn: Connection, project_id: ProjectId, role_id: ProjectRoleId, data: UpdateRoleRequest) -> None:
    with constraint_errors(ROLE_CONSTRAINTS):
        if "description" not in data.model_fields_set:
            if data.name is not None:
                await conn.execute(_PROJECT_NAME, project_id, role_id, data.name)
        elif data.name is None:
            await conn.execute(_PROJECT_DESCRIPTION, project_id, role_id, data.description)
        else:
            await conn.execute(_PROJECT_BOTH, project_id, role_id, data.name, data.description)


_ASSIGN_PROJECT_PERMISSIONS = """
    INSERT INTO project_role_permissions (role_id, permission_id)
    SELECT $1, id FROM permissions WHERE name = ANY($2::text[]) RETURNING permission_id
"""


async def assign_project_permissions(conn: Connection, role_id: ProjectRoleId, names: Collection[PermissionName]) -> None:
    if names and len(await conn.fetch(_ASSIGN_PROJECT_PERMISSIONS, role_id, list(names))) != len(names):
        raise PermissionCatalogueIncompleteError


_CLEAR_PROJECT_PERMISSIONS = "DELETE FROM project_role_permissions WHERE role_id = $1"


async def clear_project_permissions(conn: Connection, role_id: ProjectRoleId) -> None:
    await conn.execute(_CLEAR_PROJECT_PERMISSIONS, role_id)


_DELETE_PROJECT_ROLE = "DELETE FROM project_roles WHERE project_id = $1 AND id = $2 RETURNING id"


async def delete_project_role(conn: Connection, project_id: ProjectId, role_id: ProjectRoleId) -> bool:
    return await conn.fetchval(_DELETE_PROJECT_ROLE, project_id, role_id) is not None


_SURVEY_ROLES = """
    SELECT id, project_id, name, description, created_at,
           ARRAY(SELECT p.name FROM survey_role_permissions rp
                 JOIN permissions p ON p.id = rp.permission_id
                 WHERE rp.role_id = r.id ORDER BY p.name COLLATE "C") AS permissions
    FROM survey_roles r WHERE project_id = $1
"""
_LIST_SURVEY_ROLES = _SURVEY_ROLES + " ORDER BY created_at, id"


async def list_survey_roles(conn: Connection, project_id: ProjectId) -> list[SurveyRoleResponse]:
    return [SurveyRoleResponse(**row) for row in await conn.fetch(_LIST_SURVEY_ROLES, project_id)]


_READ_SURVEY_ROLE = _SURVEY_ROLES + " AND id = $2"


async def read_survey_role(conn: Connection, project_id: ProjectId, role_id: SurveyRoleId) -> SurveyRoleResponse:
    row = await conn.fetchrow(_READ_SURVEY_ROLE, project_id, role_id)
    if row is None:
        raise SurveyRoleNotFoundError
    return SurveyRoleResponse(**row)


_CREATE_SURVEY_ROLE = """
    INSERT INTO survey_roles (project_id, name, description) VALUES ($1, $2, $3)
    RETURNING id, project_id, name, description, created_at
"""


async def create_survey_role(conn: Connection, project_id: ProjectId, data: CreateSurveyRoleRequest) -> SurveyRoleResponse:
    with constraint_errors(ROLE_CONSTRAINTS):
        row = await conn.fetchrow(_CREATE_SURVEY_ROLE, project_id, data.name, data.description)
    row = require(row, RuntimeError)
    return SurveyRoleResponse(**row, permissions=sorted(data.permissions))


_SURVEY_NAME = "UPDATE survey_roles SET name = $3 WHERE project_id = $1 AND id = $2"
_SURVEY_DESCRIPTION = "UPDATE survey_roles SET description = $3 WHERE project_id = $1 AND id = $2"
_SURVEY_BOTH = "UPDATE survey_roles SET name = $3, description = $4 WHERE project_id = $1 AND id = $2"


async def update_survey_role(conn: Connection, project_id: ProjectId, role_id: SurveyRoleId, data: UpdateSurveyRoleRequest) -> None:
    with constraint_errors(ROLE_CONSTRAINTS):
        if "description" not in data.model_fields_set:
            if data.name is not None:
                await conn.execute(_SURVEY_NAME, project_id, role_id, data.name)
        elif data.name is None:
            await conn.execute(_SURVEY_DESCRIPTION, project_id, role_id, data.description)
        else:
            await conn.execute(_SURVEY_BOTH, project_id, role_id, data.name, data.description)


_ASSIGN_SURVEY_PERMISSIONS = """
    INSERT INTO survey_role_permissions (role_id, permission_id)
    SELECT $1, id FROM permissions WHERE name = ANY($2::text[]) RETURNING permission_id
"""


async def assign_survey_permissions(conn: Connection, role_id: SurveyRoleId, names: Collection[SurveyPermission]) -> None:
    if names and len(await conn.fetch(_ASSIGN_SURVEY_PERMISSIONS, role_id, list(names))) != len(names):
        raise PermissionCatalogueIncompleteError


_CLEAR_SURVEY_PERMISSIONS = "DELETE FROM survey_role_permissions WHERE role_id = $1"


async def clear_survey_permissions(conn: Connection, role_id: SurveyRoleId) -> None:
    await conn.execute(_CLEAR_SURVEY_PERMISSIONS, role_id)


_DELETE_SURVEY_ROLE = "DELETE FROM survey_roles WHERE project_id = $1 AND id = $2 RETURNING id"


async def delete_survey_role(conn: Connection, project_id: ProjectId, role_id: SurveyRoleId) -> bool:
    return await conn.fetchval(_DELETE_SURVEY_ROLE, project_id, role_id) is not None
