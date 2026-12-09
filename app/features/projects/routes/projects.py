"""Projects, and their roles. Creating and listing projects needs only a user;
operations on an existing project also need a project permission, checked by
the permission guard before the handler runs. Every role operation needs the
project's manage-roles permission."""

from litestar import Request, Router, delete, get, patch, post
from litestar.datastructures import State
from litestar.params import JSONBody

from app.api.guards import PERMISSIONS, require_permission, require_user
from app.database.sessions import DbSession
from app.features.projects.schemas import (
    CreateProjectRequest,
    CreateRoleRequest,
    ProjectPermissionsResponse,
    ProjectResponse,
    RoleResponse,
    UpdateProjectRequest,
    UpdateRoleRequest,
)
from app.features.projects.services import projects, roles
from app.models.schema.types import PathProjectId, PathProjectRoleId, UserId

MANAGE_ROLES = {"permission": PERMISSIONS.project.manage_roles}


ROUTE = "/projects"


@post(ROUTE)
async def create_project(
    data: JSONBody[CreateProjectRequest],
    request: Request[UserId, dict, State],
    core_session: DbSession,
) -> ProjectResponse:
    return await projects.create_project(core_session, request.user, data)


@get(ROUTE)
async def list_projects(
    request: Request[UserId, dict, State],
    core_session: DbSession,
) -> list[ProjectResponse]:
    return await projects.list_projects(core_session, request.user)


@get(ROUTE + "/{project_id:int}")
async def get_project(
    project_id: PathProjectId,
    request: Request[UserId, dict, State],
    core_session: DbSession,
) -> ProjectResponse:
    return await projects.get_project(core_session, request.user, project_id)


@get(ROUTE + "/{project_id:int}/my-permissions")
async def get_my_permissions(
    project_id: PathProjectId,
    request: Request[UserId, dict, State],
    core_session: DbSession,
) -> ProjectPermissionsResponse:
    return await projects.get_my_permissions(core_session, request.user, project_id)


@patch(
    ROUTE + "/{project_id:int}",
    guards=[require_permission],
    opt={"permission": PERMISSIONS.project.edit},
)
async def update_project(
    project_id: PathProjectId,
    data: JSONBody[UpdateProjectRequest],
    core_session: DbSession,
) -> ProjectResponse:
    return await projects.update_project(core_session, project_id, data)


@delete(
    ROUTE + "/{project_id:int}",
    guards=[require_permission],
    opt={"permission": PERMISSIONS.project.delete},
)
async def delete_project(
    project_id: PathProjectId,
    core_session: DbSession,
) -> None:
    await projects.delete_project(core_session, project_id)


router = Router(
    path="",
    route_handlers=[create_project, list_projects, get_project, get_my_permissions, update_project, delete_project],
    guards=[require_user],
    tags=["Projects"],
)


@get(ROUTE + "/{project_id:int}/roles", opt=MANAGE_ROLES)
async def list_roles(project_id: PathProjectId, core_session: DbSession) -> list[RoleResponse]:
    return await roles.list_project_roles(core_session, project_id)


@post(ROUTE + "/{project_id:int}/roles", opt=MANAGE_ROLES)
async def create_role(project_id: PathProjectId, data: JSONBody[CreateRoleRequest], core_session: DbSession) -> RoleResponse:
    return await roles.create_project_role(core_session, project_id, data)


@patch(ROUTE + "/{project_id:int}/roles/{role_id:int}", opt=MANAGE_ROLES)
async def update_role(
    project_id: PathProjectId,
    role_id: PathProjectRoleId,
    data: JSONBody[UpdateRoleRequest],
    core_session: DbSession,
) -> RoleResponse:
    return await roles.update_project_role(core_session, project_id, role_id, data)


@delete(ROUTE + "/{project_id:int}/roles/{role_id:int}", opt=MANAGE_ROLES)
async def delete_role(project_id: PathProjectId, role_id: PathProjectRoleId, core_session: DbSession) -> None:
    await roles.delete_project_role(core_session, project_id, role_id)


role_router = Router(
    path="",
    route_handlers=[list_roles, create_role, update_role, delete_role],
    guards=[require_permission],
    tags=["Project roles"],
)
