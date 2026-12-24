"""Project role and survey role workflows. The Owner role every project starts
with is a system role: it is listed but never changed or deleted. A survey
role grants its permissions on each survey a member is assigned it for."""

from collections.abc import Awaitable, Callable

from asyncpg import Connection, SerializationError, UniqueViolationError

from app.core.errors import ConflictError
from app.database.integrity import violated_constraint
from app.features.projects.errors import ProjectRoleNotFoundError, SurveyRoleNotFoundError, SystemRoleProtectedError
from app.features.projects.repositories import roles as repository
from app.features.projects.schemas import (
    CreateRoleRequest,
    CreateSurveyRoleRequest,
    RoleResponse,
    SurveyRoleResponse,
    UpdateRoleRequest,
    UpdateSurveyRoleRequest,
)
from app.helpers import require
from app.models.schema.types import ProjectId, ProjectRoleId, SurveyRoleId


async def edit_role[T](conn: Connection, edit: Callable[[], Awaitable[T]]) -> T:
    """Retry the whole replacement so overlapping edits cannot merge permission sets."""
    for _ in range(3):
        try:
            async with conn.transaction(isolation="serializable"):
                return await edit()
        except SerializationError:
            continue
        except UniqueViolationError as error:
            if violated_constraint(error) not in {"project_role_permissions_pkey", "survey_role_permissions_pkey"}:
                raise
    raise ConflictError


def check_custom(is_system_role: bool | None) -> None:
    """The role exists and is not a system role."""
    if require(is_system_role, ProjectRoleNotFoundError):
        raise SystemRoleProtectedError


async def list_project_roles(conn: Connection, project_id: ProjectId) -> list[RoleResponse]:
    return await repository.list_project_roles(conn, project_id)


async def create_project_role(conn: Connection, project_id: ProjectId, data: CreateRoleRequest) -> RoleResponse:
    async with conn.transaction():
        role = await repository.create_project_role(conn, project_id, data)
        await repository.assign_project_permissions(conn, role.id, data.permissions)
    return role


async def update_project_role(conn: Connection, project_id: ProjectId, role_id: ProjectRoleId, data: UpdateRoleRequest) -> RoleResponse:
    async def edit() -> RoleResponse:
        check_custom(await repository.is_system_role(conn, project_id, role_id))
        await repository.update_project_role(conn, project_id, role_id, data)
        if data.permissions is not None:
            await repository.clear_project_permissions(conn, role_id)
            await repository.assign_project_permissions(conn, role_id, data.permissions)
        return await repository.read_project_role(conn, project_id, role_id)

    return await edit_role(conn, edit)


async def delete_project_role(conn: Connection, project_id: ProjectId, role_id: ProjectRoleId) -> None:
    async with conn.transaction():
        check_custom(await repository.is_system_role(conn, project_id, role_id))
        if not await repository.delete_project_role(conn, project_id, role_id):
            raise ProjectRoleNotFoundError


async def list_survey_roles(conn: Connection, project_id: ProjectId) -> list[SurveyRoleResponse]:
    return await repository.list_survey_roles(conn, project_id)


async def create_survey_role(conn: Connection, project_id: ProjectId, data: CreateSurveyRoleRequest) -> SurveyRoleResponse:
    async with conn.transaction():
        role = await repository.create_survey_role(conn, project_id, data)
        await repository.assign_survey_permissions(conn, role.id, data.permissions)
    return role


async def update_survey_role(conn: Connection, project_id: ProjectId, role_id: SurveyRoleId, data: UpdateSurveyRoleRequest) -> SurveyRoleResponse:
    async def edit() -> SurveyRoleResponse:
        await repository.read_survey_role(conn, project_id, role_id)
        await repository.update_survey_role(conn, project_id, role_id, data)
        if data.permissions is not None:
            await repository.clear_survey_permissions(conn, role_id)
            await repository.assign_survey_permissions(conn, role_id, data.permissions)
        return await repository.read_survey_role(conn, project_id, role_id)

    return await edit_role(conn, edit)


async def delete_survey_role(conn: Connection, project_id: ProjectId, role_id: SurveyRoleId) -> None:
    async with conn.transaction():
        if not await repository.delete_survey_role(conn, project_id, role_id):
            raise SurveyRoleNotFoundError
