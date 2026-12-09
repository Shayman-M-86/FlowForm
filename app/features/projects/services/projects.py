"""Project workflows own their transactions; request state is passed per call."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.features.projects.errors import ProjectNotFoundError
from app.features.projects.repositories import projects as repository
from app.features.projects.repositories import roles
from app.features.projects.schemas import CreateProjectRequest, ProjectPermissionsResponse, ProjectResponse, UpdateProjectRequest
from app.models.schema.permissions import PERMISSIONS
from app.models.schema.responses import from_row
from app.models.schema.types import ProjectId, UserId


async def create_project(session: AsyncSession, user_id: UserId, data: CreateProjectRequest) -> ProjectResponse:
    async with session.begin():
        project = await repository.create_project(session, user_id, data)
        repository.add_response_store(session, user_id, project.id)
        role_id = await repository.create_owner_role(session, project.id)
        await roles.assign_project_permissions(session, role_id, PERMISSIONS.all())
        repository.add_membership(session, user_id, project.id, role_id)
    return from_row(ProjectResponse, project)


async def list_projects(session: AsyncSession, user_id: UserId) -> list[ProjectResponse]:
    projects = await repository.list_projects(session, user_id)
    return [from_row(ProjectResponse, project) for project in projects]


async def get_project(session: AsyncSession, user_id: UserId, project_id: ProjectId) -> ProjectResponse:
    project = await repository.get_project(session, user_id, project_id)
    if project is None:
        raise ProjectNotFoundError
    return from_row(ProjectResponse, project)


async def get_my_permissions(session: AsyncSession, user_id: UserId, project_id: ProjectId) -> ProjectPermissionsResponse:
    return ProjectPermissionsResponse(permissions=await repository.get_project_permissions(session, user_id, project_id))


async def update_project(session: AsyncSession, project_id: ProjectId, data: UpdateProjectRequest) -> ProjectResponse:
    async with session.begin():
        project = await repository.update_project(session, project_id, data)
        if project is None:
            raise ProjectNotFoundError
    return from_row(ProjectResponse, project)


async def delete_project(session: AsyncSession, project_id: ProjectId) -> None:
    """Submission sessions hold the only locators to their encrypted responses
    in the response database, so a project with any is not deleted: its
    responses are deleted through their sessions first."""
    async with session.begin():
        if not await repository.delete_project(session, project_id):
            raise ProjectNotFoundError
