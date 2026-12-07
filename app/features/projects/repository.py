"""Project queries and initial ownership records in the core database."""

from collections.abc import Sequence

from asyncpg.exceptions import ForeignKeyViolationError
from sqlalchemy import BigInteger, delete, insert, literal, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.config import PLATFORM_RESPONSE_STORE
from app.features.projects.errors import PermissionCatalogueIncompleteError, ProjectHasSubmissionsError, ProjectSlugConflictError
from app.features.projects.schemas import CreateProjectRequest, UpdateProjectRequest
from app.models.orm import (
    Permission,
    Project,
    ProjectMembership,
    ProjectRole,
    ResponseStore,
    SubmissionSession,
    project_role_permissions,
)
from app.models.schema.enums import PermissionName
from app.models.schema.permissions import PERMISSIONS
from app.models.schema.types import ProjectId, ProjectRoleId, UserId


async def list_projects(session: AsyncSession, user_id: UserId) -> Sequence[Project]:
    return (
        await session.scalars(
            select(Project)
            .join(ProjectMembership, ProjectMembership.project_id == Project.id)
            .where(ProjectMembership.user_id == user_id, ProjectMembership.status == "active")
            .order_by(Project.created_at.desc(), Project.id.desc())
        )
    ).all()


async def get_project(session: AsyncSession, user_id: UserId, project_id: ProjectId) -> Project | None:
    return await session.scalar(
        select(Project)
        .join(ProjectMembership, ProjectMembership.project_id == Project.id)
        .where(Project.id == project_id, ProjectMembership.user_id == user_id, ProjectMembership.status == "active")
    )


async def create_project(session: AsyncSession, user_id: UserId, data: CreateProjectRequest) -> Project:
    project = await session.scalar(
        pg_insert(Project)
        .values(name=data.name, slug=data.slug, created_by_user_id=user_id)
        .on_conflict_do_nothing(index_elements=[Project.slug])
        .returning(Project)
    )
    if project is None:
        raise ProjectSlugConflictError
    return project


async def update_project(session: AsyncSession, project_id: ProjectId, data: UpdateProjectRequest) -> Project | None:
    """The slug is the only unique value an update can change, so an integrity
    violation here is a slug conflict."""
    try:
        return await session.scalar(update(Project).where(Project.id == project_id).values(data.model_dump(exclude_unset=True)).returning(Project))
    except IntegrityError as error:
        raise ProjectSlugConflictError from error


def blocked_by_submission_sessions(error: IntegrityError) -> bool:
    cause = error.orig.__cause__ if error.orig is not None else None
    return isinstance(cause, ForeignKeyViolationError) and cause.as_dict().get("table_name") == SubmissionSession.__tablename__


async def delete_project(session: AsyncSession, project_id: ProjectId) -> bool:
    """Whether the project existed. Its submission sessions refuse the delete
    (RESTRICT, on the project and on each of its surveys), and so does one
    being created concurrently: its insert holds a key-share lock on the
    project, so the delete waits and then sees it."""
    try:
        deleted = await session.scalar(delete(Project).where(Project.id == project_id).returning(Project.id))
    except IntegrityError as error:
        if blocked_by_submission_sessions(error):
            raise ProjectHasSubmissionsError from error
        raise
    return deleted is not None


async def create_owner_role(session: AsyncSession, project_id: ProjectId) -> ProjectRoleId:
    return (
        await session.execute(insert(ProjectRole).values(project_id=project_id, name="Owner", is_system_role=True).returning(ProjectRole.id))
    ).scalar_one()


async def assign_owner_permissions(session: AsyncSession, role_id: ProjectRoleId) -> None:
    names = PERMISSIONS.all()
    assigned = await session.scalars(
        insert(project_role_permissions)
        .from_select(
            ["role_id", "permission_id"],
            select(literal(role_id, BigInteger), Permission.id).where(Permission.name.in_(names)),
        )
        .returning(project_role_permissions.c.permission_id)
    )
    if len(assigned.all()) != len(names):
        raise PermissionCatalogueIncompleteError


def add_membership(session: AsyncSession, user_id: UserId, project_id: ProjectId, role_id: ProjectRoleId) -> None:
    session.add(ProjectMembership(project_id=project_id, role_id=role_id, user_id=user_id))


def add_response_store(session: AsyncSession, user_id: UserId, project_id: ProjectId) -> None:
    session.add(
        ResponseStore(
            project_id=project_id,
            name="Platform Primary",
            store_type="platform_postgres",
            connection_reference=dict(PLATFORM_RESPONSE_STORE),
            created_by_user_id=user_id,
        )
    )


async def get_project_permissions(session: AsyncSession, user_id: UserId, project_id: ProjectId) -> list[PermissionName]:
    """The permissions the user's active membership grants in the project (read
    directly, not through a cached grant)."""
    permissions = await session.scalars(
        select(Permission.name)
        .join(project_role_permissions, project_role_permissions.c.permission_id == Permission.id)
        .join(ProjectMembership, ProjectMembership.role_id == project_role_permissions.c.role_id)
        .where(ProjectMembership.user_id == user_id, ProjectMembership.project_id == project_id, ProjectMembership.status == "active")
        .order_by(Permission.name)
    )
    return list(permissions)
