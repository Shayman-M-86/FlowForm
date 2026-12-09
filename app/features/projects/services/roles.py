"""Project role and survey role workflows. The Owner role every project starts
with is a system role: it is listed but never changed or deleted. A survey
role grants its permissions on each survey a member is assigned it for."""

from collections.abc import Iterable
from typing import cast

from sqlalchemy.ext.asyncio import AsyncSession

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
from app.models.orm import ProjectRole, SurveyRole
from app.models.schema.enums import ProjectPermission, SurveyPermission
from app.models.schema.types import ProjectId, ProjectRoleId, SurveyRoleId


def read_project_role(role: ProjectRole, permissions: Iterable[str] | None = None) -> RoleResponse:
    """The role with ``permissions``, or else with those loaded on it, sorted by name.
    A project role is only ever given project permissions."""
    names = [permission.name for permission in role.permissions] if permissions is None else permissions
    return RoleResponse(
        id=role.id,
        project_id=role.project_id,
        name=role.name,
        description=role.description,
        is_system_role=role.is_system_role,
        permissions=sorted(cast(Iterable[ProjectPermission], names)),
        created_at=role.created_at,
    )


def check_custom(is_system_role: bool | None) -> None:
    """The role exists and is not a system role."""
    if is_system_role is None:
        raise ProjectRoleNotFoundError
    if is_system_role:
        raise SystemRoleProtectedError


async def list_project_roles(session: AsyncSession, project_id: ProjectId) -> list[RoleResponse]:
    return [read_project_role(role) for role in await repository.list_project_roles(session, project_id)]


async def create_project_role(session: AsyncSession, project_id: ProjectId, data: CreateRoleRequest) -> RoleResponse:
    async with session.begin():
        role = await repository.create_project_role(session, project_id, data)
        await repository.assign_project_permissions(session, role.id, data.permissions)
    return read_project_role(role, data.permissions)


async def update_project_role(session: AsyncSession, project_id: ProjectId, role_id: ProjectRoleId, data: UpdateRoleRequest) -> RoleResponse:
    async with session.begin():
        check_custom(await repository.lock_project_role(session, project_id, role_id))
        await repository.update_project_role(session, project_id, role_id, data)
        if data.permissions is not None:
            await repository.clear_project_permissions(session, role_id)
            await repository.assign_project_permissions(session, role_id, data.permissions)
        role = await repository.read_project_role(session, project_id, role_id)
    return read_project_role(role)


async def delete_project_role(session: AsyncSession, project_id: ProjectId, role_id: ProjectRoleId) -> None:
    async with session.begin():
        check_custom(await repository.is_system_role(session, project_id, role_id))
        if not await repository.delete_project_role(session, project_id, role_id):
            raise ProjectRoleNotFoundError


def read_survey_role(role: SurveyRole, permissions: Iterable[str] | None = None) -> SurveyRoleResponse:
    """The role with ``permissions``, or else with those loaded on it, sorted by name.
    A survey role is only ever given survey permissions."""
    names = [permission.name for permission in role.permissions] if permissions is None else permissions
    return SurveyRoleResponse(
        id=role.id,
        project_id=role.project_id,
        name=role.name,
        description=role.description,
        permissions=sorted(cast(Iterable[SurveyPermission], names)),
        created_at=role.created_at,
    )


async def list_survey_roles(session: AsyncSession, project_id: ProjectId) -> list[SurveyRoleResponse]:
    return [read_survey_role(role) for role in await repository.list_survey_roles(session, project_id)]


async def create_survey_role(session: AsyncSession, project_id: ProjectId, data: CreateSurveyRoleRequest) -> SurveyRoleResponse:
    async with session.begin():
        role = await repository.create_survey_role(session, project_id, data)
        await repository.assign_survey_permissions(session, role.id, data.permissions)
    return read_survey_role(role, data.permissions)


async def update_survey_role(
    session: AsyncSession, project_id: ProjectId, role_id: SurveyRoleId, data: UpdateSurveyRoleRequest
) -> SurveyRoleResponse:
    async with session.begin():
        if await repository.lock_survey_role(session, project_id, role_id) is None:
            raise SurveyRoleNotFoundError
        await repository.update_survey_role(session, project_id, role_id, data)
        if data.permissions is not None:
            await repository.clear_survey_permissions(session, role_id)
            await repository.assign_survey_permissions(session, role_id, data.permissions)
        role = await repository.read_survey_role(session, project_id, role_id)
    return read_survey_role(role)


async def delete_survey_role(session: AsyncSession, project_id: ProjectId, role_id: SurveyRoleId) -> None:
    async with session.begin():
        if not await repository.delete_survey_role(session, project_id, role_id):
            raise SurveyRoleNotFoundError
