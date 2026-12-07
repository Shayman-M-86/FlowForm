"""Project membership queries, each scoped to the membership's project."""

from asyncpg.exceptions import ForeignKeyViolationError
from sqlalchemy import Select, delete, false, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.project_members.errors import MemberRoleNotFoundError
from app.features.project_members.schemas import MemberRead, UpdateMemberRequest
from app.models.orm import ProjectMembership, ProjectRole, User
from app.models.schema.types import MembershipId, ProjectId, ProjectRoleId


def members(project_id: ProjectId) -> Select:
    """The project's memberships with the columns of ``MemberRead``."""
    return (
        select(
            ProjectMembership.id,
            ProjectMembership.user_id,
            User.email,
            User.display_name,
            ProjectMembership.role_id,
            # A member without a role is not the owner.
            func.coalesce(ProjectRole.is_system_role, false()).label("is_owner"),
            ProjectMembership.status,
            ProjectMembership.created_at.label("joined_at"),
        )
        .join(User, User.id == ProjectMembership.user_id)
        .outerjoin(
            ProjectRole,
            (ProjectRole.project_id == ProjectMembership.project_id) & (ProjectRole.id == ProjectMembership.role_id),
        )
        .where(ProjectMembership.project_id == project_id)
    )


async def list_members(session: AsyncSession, project_id: ProjectId) -> list[MemberRead]:
    rows = await session.execute(members(project_id).order_by(ProjectMembership.created_at, ProjectMembership.id))
    return [MemberRead.model_validate(row._mapping) for row in rows]


ROLE_KEY = "fk_project_memberships_role_same_project"


async def get_member(session: AsyncSession, project_id: ProjectId, membership_id: MembershipId) -> MemberRead | None:
    """The membership, or None when the project has no such membership."""
    row = (await session.execute(members(project_id).where(ProjectMembership.id == membership_id))).one_or_none()
    return None if row is None else MemberRead.model_validate(row._mapping)


async def is_system_role(session: AsyncSession, project_id: ProjectId, role_id: ProjectRoleId) -> bool | None:
    """Whether the role is a system role, or None when the project has no such role."""
    return await session.scalar(select(ProjectRole.is_system_role).where(ProjectRole.project_id == project_id, ProjectRole.id == role_id))


async def update_member(session: AsyncSession, project_id: ProjectId, membership_id: MembershipId, data: UpdateMemberRequest) -> None:
    """The membership's foreign key holds a new role until commit; one deleted
    since it was read is not found."""
    try:
        await session.execute(
            update(ProjectMembership)
            .where(ProjectMembership.project_id == project_id, ProjectMembership.id == membership_id)
            .values(data.model_dump(exclude_unset=True))
        )
    except IntegrityError as error:
        cause = error.orig.__cause__ if error.orig is not None else None
        if isinstance(cause, ForeignKeyViolationError) and cause.as_dict().get("constraint_name") == ROLE_KEY:
            raise MemberRoleNotFoundError from error
        raise


async def delete_member(session: AsyncSession, project_id: ProjectId, membership_id: MembershipId) -> bool:
    """Whether the project had the membership. The member's survey roles go with it."""
    deleted = await session.scalar(
        delete(ProjectMembership)
        .where(ProjectMembership.project_id == project_id, ProjectMembership.id == membership_id)
        .returning(ProjectMembership.id)
    )
    return deleted is not None
