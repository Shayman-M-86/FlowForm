"""Project role and survey role queries, each scoped to the role's project. A
survey role is defined by the project and granted on individual surveys."""

from collections.abc import Collection, Sequence

from sqlalchemy import BigInteger, delete, literal, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.features.projects.errors import PermissionCatalogueIncompleteError, ProjectRoleNameConflictError, SurveyRoleNameConflictError
from app.features.projects.schemas import CreateRoleRequest, CreateSurveyRoleRequest, UpdateRoleRequest, UpdateSurveyRoleRequest
from app.models.orm import Permission, ProjectRole, SurveyRole, project_role_permissions, survey_role_permissions
from app.models.schema.enums import PermissionName, SurveyPermission
from app.models.schema.types import ProjectId, ProjectRoleId, SurveyRoleId

# ── Project roles ──────────────────────────────────────────────────────────────


async def list_project_roles(session: AsyncSession, project_id: ProjectId) -> Sequence[ProjectRole]:
    return (
        await session.scalars(
            select(ProjectRole)
            .options(selectinload(ProjectRole.permissions))
            .where(ProjectRole.project_id == project_id)
            .order_by(ProjectRole.created_at, ProjectRole.id)
        )
    ).all()


async def read_project_role(session: AsyncSession, project_id: ProjectId, role_id: ProjectRoleId) -> ProjectRole:
    """The role as it now is in this transaction, replacing any copy loaded earlier."""
    return (
        await session.scalars(
            select(ProjectRole)
            .options(selectinload(ProjectRole.permissions))
            .where(ProjectRole.project_id == project_id, ProjectRole.id == role_id)
            .execution_options(populate_existing=True)
        )
    ).one()


async def is_system_role(session: AsyncSession, project_id: ProjectId, role_id: ProjectRoleId) -> bool | None:
    """Whether the role is a system role, or None when the project has no such
    role. It never changes, so it is read without a lock."""
    return await session.scalar(select(ProjectRole.is_system_role).where(ProjectRole.project_id == project_id, ProjectRole.id == role_id))


async def lock_project_role(session: AsyncSession, project_id: ProjectId, role_id: ProjectRoleId) -> bool | None:
    """Lock the role until the transaction ends, so concurrent replacements of
    its permissions take turns (a permissions-only update writes no role
    column). Whether it is a system role, or None when the project has no such role."""
    return await session.scalar(
        select(ProjectRole.is_system_role).where(ProjectRole.project_id == project_id, ProjectRole.id == role_id).with_for_update()
    )


async def create_project_role(session: AsyncSession, project_id: ProjectId, data: CreateRoleRequest) -> ProjectRole:
    role = (
        await session.scalars(
            insert(ProjectRole)
            .values(project_id=project_id, name=data.name, description=data.description)
            .on_conflict_do_nothing(index_elements=[ProjectRole.project_id, ProjectRole.name])
            .returning(ProjectRole)
        )
    ).one_or_none()
    if role is None:
        raise ProjectRoleNameConflictError
    return role


async def update_project_role(session: AsyncSession, project_id: ProjectId, role_id: ProjectRoleId, data: UpdateRoleRequest) -> None:
    """Change the role's own columns. The name is the only unique value they
    hold, so an integrity violation here is a name conflict."""
    columns = data.model_dump(exclude_unset=True, exclude={"permissions"})
    if not columns:
        return
    try:
        await session.execute(update(ProjectRole).where(ProjectRole.project_id == project_id, ProjectRole.id == role_id).values(columns))
    except IntegrityError as error:
        raise ProjectRoleNameConflictError from error


async def assign_project_permissions(session: AsyncSession, role_id: ProjectRoleId, names: Collection[PermissionName]) -> None:
    assigned = await session.scalars(
        insert(project_role_permissions)
        .from_select(["role_id", "permission_id"], select(literal(role_id, BigInteger), Permission.id).where(Permission.name.in_(names)))
        .returning(project_role_permissions.c.permission_id)
    )
    if len(assigned.all()) != len(names):
        raise PermissionCatalogueIncompleteError


async def clear_project_permissions(session: AsyncSession, role_id: ProjectRoleId) -> None:
    await session.execute(delete(project_role_permissions).where(project_role_permissions.c.role_id == role_id))


async def delete_project_role(session: AsyncSession, project_id: ProjectId, role_id: ProjectRoleId) -> bool:
    """Whether the project had the role. Members holding it keep their
    membership without a role."""
    deleted = await session.scalar(
        delete(ProjectRole).where(ProjectRole.project_id == project_id, ProjectRole.id == role_id).returning(ProjectRole.id)
    )
    return deleted is not None


# ── Survey roles ───────────────────────────────────────────────────────────────


async def list_survey_roles(session: AsyncSession, project_id: ProjectId) -> Sequence[SurveyRole]:
    return (
        await session.scalars(
            select(SurveyRole)
            .options(selectinload(SurveyRole.permissions))
            .where(SurveyRole.project_id == project_id)
            .order_by(SurveyRole.created_at, SurveyRole.id)
        )
    ).all()


async def read_survey_role(session: AsyncSession, project_id: ProjectId, role_id: SurveyRoleId) -> SurveyRole:
    """The role as it now is in this transaction, replacing any copy loaded earlier."""
    return (
        await session.scalars(
            select(SurveyRole)
            .options(selectinload(SurveyRole.permissions))
            .where(SurveyRole.project_id == project_id, SurveyRole.id == role_id)
            .execution_options(populate_existing=True)
        )
    ).one()


async def lock_survey_role(session: AsyncSession, project_id: ProjectId, role_id: SurveyRoleId) -> SurveyRoleId | None:
    """Lock the role until the transaction ends; None when the project has no such role."""
    return await session.scalar(select(SurveyRole.id).where(SurveyRole.project_id == project_id, SurveyRole.id == role_id).with_for_update())


async def create_survey_role(session: AsyncSession, project_id: ProjectId, data: CreateSurveyRoleRequest) -> SurveyRole:
    role = (
        await session.scalars(
            insert(SurveyRole)
            .values(project_id=project_id, name=data.name, description=data.description)
            .on_conflict_do_nothing(index_elements=[SurveyRole.project_id, SurveyRole.name])
            .returning(SurveyRole)
        )
    ).one_or_none()
    if role is None:
        raise SurveyRoleNameConflictError
    return role


async def update_survey_role(session: AsyncSession, project_id: ProjectId, role_id: SurveyRoleId, data: UpdateSurveyRoleRequest) -> None:
    """Change the role's own columns. The name is the only unique value they
    hold, so an integrity violation here is a name conflict."""
    columns = data.model_dump(exclude_unset=True, exclude={"permissions"})
    if not columns:
        return
    try:
        await session.execute(update(SurveyRole).where(SurveyRole.project_id == project_id, SurveyRole.id == role_id).values(columns))
    except IntegrityError as error:
        raise SurveyRoleNameConflictError from error


async def assign_survey_permissions(session: AsyncSession, role_id: SurveyRoleId, names: Collection[SurveyPermission]) -> None:
    assigned = await session.scalars(
        insert(survey_role_permissions)
        .from_select(["role_id", "permission_id"], select(literal(role_id, BigInteger), Permission.id).where(Permission.name.in_(names)))
        .returning(survey_role_permissions.c.permission_id)
    )
    if len(assigned.all()) != len(names):
        raise PermissionCatalogueIncompleteError


async def clear_survey_permissions(session: AsyncSession, role_id: SurveyRoleId) -> None:
    await session.execute(delete(survey_role_permissions).where(survey_role_permissions.c.role_id == role_id))


async def delete_survey_role(session: AsyncSession, project_id: ProjectId, role_id: SurveyRoleId) -> bool:
    """Whether the project had the role. Assignments of the role to members go with it."""
    deleted = await session.scalar(delete(SurveyRole).where(SurveyRole.project_id == project_id, SurveyRole.id == role_id).returning(SurveyRole.id))
    return deleted is not None
