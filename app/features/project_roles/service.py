"""Project role workflows. The Owner role every project starts with is a system
role: it is listed but never changed or deleted."""

from collections.abc import Iterable

from sqlalchemy.ext.asyncio import AsyncSession

from app.features.project_roles import repository
from app.features.project_roles.errors import ProjectRoleNotFoundError, SystemRoleProtectedError
from app.features.project_roles.schemas import CreateRoleRequest, RoleRead, UpdateRoleRequest
from app.models.orm import ProjectRole
from app.models.schema.enums import ProjectPermission
from app.models.schema.types import ProjectId, ProjectRoleId


def read(role: ProjectRole, permissions: Iterable[str] | None = None) -> RoleRead:
    """The role with ``permissions``, or else with those loaded on it. Permission
    names are validated as project permissions, the only ones a project role is given."""
    names = [permission.name for permission in role.permissions] if permissions is None else permissions
    return RoleRead.model_validate(
        {
            "id": role.id,
            "project_id": role.project_id,
            "name": role.name,
            "description": role.description,
            "is_system_role": role.is_system_role,
            "permissions": sorted(names),
            "created_at": role.created_at,
        }
    )


def check_custom(is_system_role: bool | None) -> None:
    """The role exists and is not a system role."""
    if is_system_role is None:
        raise ProjectRoleNotFoundError
    if is_system_role:
        raise SystemRoleProtectedError


async def replace_permissions(session: AsyncSession, role_id: ProjectRoleId, permissions: frozenset[ProjectPermission] | None) -> None:
    """None leaves the role's permissions unchanged."""
    if permissions is None:
        return
    await repository.clear_permissions(session, role_id)
    await repository.assign_permissions(session, role_id, permissions)


async def list_roles(session: AsyncSession, project_id: ProjectId) -> list[RoleRead]:
    return [read(role) for role in await repository.list_roles(session, project_id)]


async def create_role(session: AsyncSession, project_id: ProjectId, data: CreateRoleRequest) -> RoleRead:
    async with session.begin():
        role = await repository.create_role(session, project_id, data)
        await repository.assign_permissions(session, role.id, data.permissions)
    return read(role, data.permissions)


async def update_role(session: AsyncSession, project_id: ProjectId, role_id: ProjectRoleId, data: UpdateRoleRequest) -> RoleRead:
    async with session.begin():
        check_custom(await repository.lock_role(session, project_id, role_id))
        await repository.update_role(session, project_id, role_id, data)
        await replace_permissions(session, role_id, data.permissions)
        role = await repository.read_role(session, project_id, role_id)
    return read(role)


async def delete_role(session: AsyncSession, project_id: ProjectId, role_id: ProjectRoleId) -> None:
    async with session.begin():
        check_custom(await repository.is_system_role(session, project_id, role_id))
        if not await repository.delete_role(session, project_id, role_id):
            raise ProjectRoleNotFoundError
