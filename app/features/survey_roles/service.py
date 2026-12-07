"""Survey role workflows. A survey role grants its permissions on each survey
a member is assigned it for (``survey_members``)."""

from collections.abc import Iterable

from sqlalchemy.ext.asyncio import AsyncSession

from app.features.survey_roles import repository
from app.features.survey_roles.errors import SurveyRoleNotFoundError
from app.features.survey_roles.schemas import CreateSurveyRoleRequest, SurveyRoleRead, UpdateSurveyRoleRequest
from app.models.orm import SurveyRole
from app.models.schema.enums import SurveyPermission
from app.models.schema.types import ProjectId, SurveyRoleId


def read(role: SurveyRole, permissions: Iterable[str] | None = None) -> SurveyRoleRead:
    """The role with ``permissions``, or else with those loaded on it. Permission
    names are validated as survey permissions, the only ones a survey role is given."""
    names = [permission.name for permission in role.permissions] if permissions is None else permissions
    return SurveyRoleRead.model_validate(
        {
            "id": role.id,
            "project_id": role.project_id,
            "name": role.name,
            "description": role.description,
            "permissions": sorted(names),
            "created_at": role.created_at,
        }
    )


async def replace_permissions(session: AsyncSession, role_id: SurveyRoleId, permissions: frozenset[SurveyPermission] | None) -> None:
    """None leaves the role's permissions unchanged."""
    if permissions is None:
        return
    await repository.clear_permissions(session, role_id)
    await repository.assign_permissions(session, role_id, permissions)


async def list_roles(session: AsyncSession, project_id: ProjectId) -> list[SurveyRoleRead]:
    return [read(role) for role in await repository.list_roles(session, project_id)]


async def create_role(session: AsyncSession, project_id: ProjectId, data: CreateSurveyRoleRequest) -> SurveyRoleRead:
    async with session.begin():
        role = await repository.create_role(session, project_id, data)
        await repository.assign_permissions(session, role.id, data.permissions)
    return read(role, data.permissions)


async def update_role(session: AsyncSession, project_id: ProjectId, role_id: SurveyRoleId, data: UpdateSurveyRoleRequest) -> SurveyRoleRead:
    async with session.begin():
        if await repository.lock_role(session, project_id, role_id) is None:
            raise SurveyRoleNotFoundError
        await repository.update_role(session, project_id, role_id, data)
        await replace_permissions(session, role_id, data.permissions)
        role = await repository.read_role(session, project_id, role_id)
    return read(role)


async def delete_role(session: AsyncSession, project_id: ProjectId, role_id: SurveyRoleId) -> None:
    async with session.begin():
        if not await repository.delete_role(session, project_id, role_id):
            raise SurveyRoleNotFoundError
