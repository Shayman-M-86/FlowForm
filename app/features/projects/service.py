"""Project workflows own their transactions; request state is passed per call."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.features.projects import repository
from app.features.projects.errors import ProjectHasSubmissionsError, ProjectNotFoundError
from app.features.projects.schemas import CreateProjectRequest, ProjectPermissions, ProjectRead, UpdateProjectRequest
from app.models.schema.types import ProjectId, UserId


async def create_project(session: AsyncSession, user_id: UserId, data: CreateProjectRequest) -> ProjectRead:
    async with session.begin():
        project = await repository.create_project(session, user_id, data)
        repository.add_response_store(session, user_id, project.id)
        role_id = await repository.create_owner_role(session, project.id)
        await repository.assign_owner_permissions(session, role_id)
        repository.add_membership(session, user_id, project.id, role_id)
    return ProjectRead.model_validate(project)


async def list_projects(session: AsyncSession, user_id: UserId) -> list[ProjectRead]:
    projects = await repository.list_projects(session, user_id)
    return [ProjectRead.model_validate(project) for project in projects]


async def get_project(session: AsyncSession, user_id: UserId, project_id: ProjectId) -> ProjectRead:
    project = await repository.get_project(session, user_id, project_id)
    if project is None:
        raise ProjectNotFoundError
    return ProjectRead.model_validate(project)


async def get_my_permissions(session: AsyncSession, user_id: UserId, project_id: ProjectId) -> ProjectPermissions:
    return ProjectPermissions(permissions=await repository.get_project_permissions(session, user_id, project_id))


async def update_project(session: AsyncSession, project_id: ProjectId, data: UpdateProjectRequest) -> ProjectRead:
    async with session.begin():
        project = await repository.update_project(session, project_id, data)
        if project is None:
            raise ProjectNotFoundError
    return ProjectRead.model_validate(project)


async def delete_project(session: AsyncSession, project_id: ProjectId) -> None:
    """Submission sessions hold the only locators to their encrypted responses
    in the response database, so a project with any is not deleted: its
    responses are deleted through their sessions first."""
    async with session.begin():
        if await repository.lock_project(session, project_id) is None:
            raise ProjectNotFoundError
        if await repository.has_submission_sessions(session, project_id):
            raise ProjectHasSubmissionsError
        await repository.delete_project(session, project_id)
