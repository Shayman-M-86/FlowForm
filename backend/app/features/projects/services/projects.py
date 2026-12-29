"""Project workflows own their transactions; request state is passed per call."""

from asyncpg import Connection

from app.features.projects.errors import ProjectNotFoundError
from app.features.projects.repositories import projects as repository
from app.features.projects.repositories import roles
from app.features.projects.schemas import CreateProjectRequest, ProjectPermissionsResponse, ProjectResponse, UpdateProjectRequest
from app.helpers import require
from app.models.schema.permissions import PERMISSIONS
from app.models.schema.types import ProjectId, UserId


async def create_project(conn: Connection, user_id: UserId, data: CreateProjectRequest) -> ProjectResponse:
    async with conn.transaction():
        project = await repository.create_project(conn, user_id, data)
        await repository.add_response_store(conn, user_id, project.id)
        role_id = await repository.create_owner_role(conn, project.id)
        await roles.assign_project_permissions(conn, role_id, PERMISSIONS.all())
        await repository.add_membership(conn, user_id, project.id, role_id)
    return project


async def list_projects(conn: Connection, user_id: UserId) -> list[ProjectResponse]:
    return await repository.list_projects(conn, user_id)


async def get_project(conn: Connection, user_id: UserId, project_id: ProjectId) -> ProjectResponse:
    project = require(await repository.get_project(conn, user_id, project_id), ProjectNotFoundError)
    return project


async def get_my_permissions(conn: Connection, user_id: UserId, project_id: ProjectId) -> ProjectPermissionsResponse:
    return ProjectPermissionsResponse(permissions=await repository.get_project_permissions(conn, user_id, project_id))


async def update_project(conn: Connection, project_id: ProjectId, data: UpdateProjectRequest) -> ProjectResponse:
    async with conn.transaction():
        project = require(await repository.update_project(conn, project_id, data), ProjectNotFoundError)
    return project


async def delete_project(conn: Connection, project_id: ProjectId) -> None:
    """Submission sessions hold the only locators to their encrypted responses
    in the response database, so a project with any is not deleted: its
    responses are deleted through their sessions first."""
    async with conn.transaction():
        if not await repository.delete_project(conn, project_id):
            raise ProjectNotFoundError
