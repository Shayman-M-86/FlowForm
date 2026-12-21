"""Project queries and initial ownership records in the core database."""

from collections.abc import Sequence

from sqlalchemy import bindparam, delete, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.config import PLATFORM_RESPONSE_STORE
from app.database.integrity import constraint_errors
from app.features.projects.errors import ProjectHasSubmissionsError, ProjectSlugConflictError
from app.features.projects.schemas import CreateProjectRequest, UpdateProjectRequest
from app.models.orm import (
    Permission,
    Project,
    ProjectMembership,
    ProjectRole,
    ResponseStore,
    project_role_permissions,
)
from app.models.schema.enums import PermissionName
from app.models.schema.types import ProjectId, ProjectRoleId, UserId

PROJECT_CONSTRAINTS = {
    "uq_projects_slug": ProjectSlugConflictError,
    "submission_sessions_project_id_fkey": ProjectHasSubmissionsError,
    "fk_submission_sessions_survey_same_project": ProjectHasSubmissionsError,
    "fk_submission_sessions_version_same_survey": ProjectHasSubmissionsError,
    "fk_submission_sessions_key_version_same_survey": ProjectHasSubmissionsError,
    "fk_submission_sessions_store_same_project": ProjectHasSubmissionsError,
}

_LIST_PROJECTS = (
    select(Project)
    .join(ProjectMembership, ProjectMembership.project_id == Project.id)
    .where(ProjectMembership.user_id == bindparam("user_id"), ProjectMembership.status == "active")
    .order_by(Project.created_at.desc(), Project.id.desc())
)


async def list_projects(session: AsyncSession, user_id: UserId) -> Sequence[Project]:
    return (await session.scalars(_LIST_PROJECTS, {"user_id": user_id})).all()


_GET_PROJECT = (
    select(Project)
    .join(ProjectMembership, ProjectMembership.project_id == Project.id)
    .where(Project.id == bindparam("project_id"), ProjectMembership.user_id == bindparam("user_id"), ProjectMembership.status == "active")
)


async def get_project(session: AsyncSession, user_id: UserId, project_id: ProjectId) -> Project | None:
    return await session.scalar(_GET_PROJECT, {"user_id": user_id, "project_id": project_id})


_CREATE_PROJECT = (
    insert(Project)
    .values(name=bindparam("name"), slug=bindparam("slug"), created_by_user_id=bindparam("user_id"))
    .returning(Project)
    .execution_options(dml_strategy="orm")
)


async def create_project(session: AsyncSession, user_id: UserId, data: CreateProjectRequest) -> Project:
    with constraint_errors(PROJECT_CONSTRAINTS):
        return (await session.scalars(_CREATE_PROJECT, {"name": data.name, "slug": data.slug, "user_id": user_id})).one()


# Dynamic: a partial update sets only the columns the request gives, so ``.values()`` is added per call.
_UPDATE_PROJECT = update(Project).where(Project.id == bindparam("project_id")).returning(Project).execution_options(synchronize_session=False)


async def update_project(session: AsyncSession, project_id: ProjectId, data: UpdateProjectRequest) -> Project | None:
    with constraint_errors(PROJECT_CONSTRAINTS):
        # flowcheck: ignore[FF-N-002] partial update: the SET clause holds only the columns the request gives
        return await session.scalar(_UPDATE_PROJECT.values(data.model_dump(exclude_unset=True)), {"project_id": project_id})


_DELETE_PROJECT = delete(Project).where(Project.id == bindparam("project_id")).returning(Project.id).execution_options(synchronize_session=False)


async def delete_project(session: AsyncSession, project_id: ProjectId) -> bool:
    """Whether the project existed. Its submission sessions refuse the delete
    (RESTRICT, on the project and on each of its surveys), and so does one
    being created concurrently: its insert holds a key-share lock on the
    project, so the delete waits and then sees it."""
    with constraint_errors(PROJECT_CONSTRAINTS):
        deleted = await session.scalar(_DELETE_PROJECT, {"project_id": project_id})
    return deleted is not None


_CREATE_OWNER_ROLE = (
    insert(ProjectRole)
    .values(project_id=bindparam("project_id"), name="Owner", is_system_role=True)
    .returning(ProjectRole.id)
    .execution_options(dml_strategy="orm")
)


async def create_owner_role(session: AsyncSession, project_id: ProjectId) -> ProjectRoleId:
    return (await session.execute(_CREATE_OWNER_ROLE, {"project_id": project_id})).scalar_one()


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


_GET_PROJECT_PERMISSIONS = (
    select(Permission.name)
    .join(project_role_permissions, project_role_permissions.c.permission_id == Permission.id)
    .join(ProjectMembership, ProjectMembership.role_id == project_role_permissions.c.role_id)
    .where(
        ProjectMembership.user_id == bindparam("user_id"),
        ProjectMembership.project_id == bindparam("project_id"),
        ProjectMembership.status == "active",
    )
    .order_by(Permission.name)
)


async def get_project_permissions(session: AsyncSession, user_id: UserId, project_id: ProjectId) -> list[PermissionName]:
    """The permissions the user's active membership grants in the project (read
    directly, not through a cached grant)."""
    return list(await session.scalars(_GET_PROJECT_PERMISSIONS, {"user_id": user_id, "project_id": project_id}))
