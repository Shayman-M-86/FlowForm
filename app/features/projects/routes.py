"""Projects expose user-only operations, each through the projects service.

Operations on an existing project also require a project permission, checked by
the permission guard before the handler runs."""

from litestar import Request, Router, delete, get, patch, post
from litestar.datastructures import State
from litestar.params import JSONBody

from app.api.guards.permissions.guard import require_permission
from app.api.guards.permissions.permission_set import PERMISSIONS
from app.api.guards.user import require_user
from app.database.sessions import DbSession
from app.features.projects import service
from app.features.projects.schemas import CreateProjectRequest, ProjectPermissions, ProjectRead, UpdateProjectRequest
from app.models.schema.types import PathProjectId, UserId


@post()
async def create_project(
    data: JSONBody[CreateProjectRequest],
    request: Request[UserId, dict, State],
    core_session: DbSession,
) -> ProjectRead:
    return await service.create_project(core_session, request.user, data)


@get()
async def list_projects(
    request: Request[UserId, dict, State],
    core_session: DbSession,
) -> list[ProjectRead]:
    return await service.list_projects(core_session, request.user)


@get("/{project_id:int}")
async def get_project(
    project_id: PathProjectId,
    request: Request[UserId, dict, State],
    core_session: DbSession,
) -> ProjectRead:
    return await service.get_project(core_session, request.user, project_id)


@get("/{project_id:int}/my-permissions")
async def get_my_permissions(
    project_id: PathProjectId,
    request: Request[UserId, dict, State],
    core_session: DbSession,
) -> ProjectPermissions:
    return await service.get_my_permissions(core_session, request.user, project_id)


@patch(
    "/{project_id:int}",
    guards=[require_permission],
    opt={"permission": PERMISSIONS.project.edit, "resource": "project"},
)
async def update_project(
    project_id: PathProjectId,
    data: JSONBody[UpdateProjectRequest],
    core_session: DbSession,
) -> ProjectRead:
    return await service.update_project(core_session, project_id, data)


@delete(
    "/{project_id:int}",
    guards=[require_permission],
    opt={"permission": PERMISSIONS.project.delete, "resource": "project"},
)
async def delete_project(
    project_id: PathProjectId,
    core_session: DbSession,
) -> None:
    await service.delete_project(core_session, project_id)


router = Router(
    path="/projects",
    route_handlers=[create_project, list_projects, get_project, get_my_permissions, update_project, delete_project],
    guards=[require_user],
    tags=["Projects"],
)
