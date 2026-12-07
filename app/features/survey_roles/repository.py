"""Survey role queries, each scoped to the role's project."""

from collections.abc import Sequence, Set

from sqlalchemy import BigInteger, delete, literal, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.features.survey_roles.errors import PermissionCatalogueIncompleteError, SurveyRoleNameConflictError
from app.features.survey_roles.schemas import CreateSurveyRoleRequest, UpdateSurveyRoleRequest
from app.models.orm import Permission, SurveyRole, survey_role_permissions
from app.models.schema.enums import SurveyPermission
from app.models.schema.types import ProjectId, SurveyRoleId


async def list_roles(session: AsyncSession, project_id: ProjectId) -> Sequence[SurveyRole]:
    return (
        await session.scalars(
            select(SurveyRole)
            .options(selectinload(SurveyRole.permissions))
            .where(SurveyRole.project_id == project_id)
            .order_by(SurveyRole.created_at, SurveyRole.id)
        )
    ).all()


async def read_role(session: AsyncSession, project_id: ProjectId, role_id: SurveyRoleId) -> SurveyRole:
    """The role as it now is in this transaction, replacing any copy loaded earlier."""
    return (
        await session.scalars(
            select(SurveyRole)
            .options(selectinload(SurveyRole.permissions))
            .where(SurveyRole.project_id == project_id, SurveyRole.id == role_id)
            .execution_options(populate_existing=True)
        )
    ).one()


async def lock_role(session: AsyncSession, project_id: ProjectId, role_id: SurveyRoleId) -> SurveyRoleId | None:
    """Lock the role until the transaction ends; None when the project has no such role."""
    return await session.scalar(select(SurveyRole.id).where(SurveyRole.project_id == project_id, SurveyRole.id == role_id).with_for_update())


async def create_role(session: AsyncSession, project_id: ProjectId, data: CreateSurveyRoleRequest) -> SurveyRole:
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


async def update_role(session: AsyncSession, project_id: ProjectId, role_id: SurveyRoleId, data: UpdateSurveyRoleRequest) -> None:
    """Change the role's own columns. The name is the only unique value they
    hold, so an integrity violation here is a name conflict."""
    columns = data.model_dump(exclude_unset=True, exclude={"permissions"})
    if not columns:
        return
    try:
        await session.execute(update(SurveyRole).where(SurveyRole.project_id == project_id, SurveyRole.id == role_id).values(columns))
    except IntegrityError as error:
        raise SurveyRoleNameConflictError from error


async def clear_permissions(session: AsyncSession, role_id: SurveyRoleId) -> None:
    await session.execute(delete(survey_role_permissions).where(survey_role_permissions.c.role_id == role_id))


async def assign_permissions(session: AsyncSession, role_id: SurveyRoleId, names: Set[SurveyPermission]) -> None:
    assigned = await session.scalars(
        insert(survey_role_permissions)
        .from_select(
            ["role_id", "permission_id"],
            select(literal(role_id, BigInteger), Permission.id).where(Permission.name.in_(names)),
        )
        .returning(survey_role_permissions.c.permission_id)
    )
    if len(assigned.all()) != len(names):
        raise PermissionCatalogueIncompleteError


async def delete_role(session: AsyncSession, project_id: ProjectId, role_id: SurveyRoleId) -> bool:
    """Whether the project had the role. Assignments of the role to members go with it."""
    deleted = await session.scalar(delete(SurveyRole).where(SurveyRole.project_id == project_id, SurveyRole.id == role_id).returning(SurveyRole.id))
    return deleted is not None
