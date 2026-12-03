"""Project roles: every operation requires the project's manage-roles permission."""

from litestar import Router, delete, get, patch, post
from litestar.params import JSONBody

from app.api.guards.permissions.guard import require_permission
from app.api.guards.permissions.permission_set import PERMISSIONS
from app.database.sessions import DbSession
from app.features.project_roles import service
from app.features.project_roles.schemas import CreateRoleRequest, RoleRead, UpdateRoleRequest
from app.models.schema.types import PathProjectId, PathProjectRoleId

MANAGE_ROLES = {"permission": PERMISSIONS.project.manage_roles, "resource": "project"}


@get(opt=MANAGE_ROLES)
async def list_roles(project_id: PathProjectId, core_session: DbSession) -> list[RoleRead]:
    return await service.list_roles(core_session, project_id)


@post(opt=MANAGE_ROLES)
async def create_role(project_id: PathProjectId, data: JSONBody[CreateRoleRequest], core_session: DbSession) -> RoleRead:
    return await service.create_role(core_session, project_id, data)


@patch("/{role_id:int}", opt=MANAGE_ROLES)
async def update_role(
    project_id: PathProjectId,
    role_id: PathProjectRoleId,
    data: JSONBody[UpdateRoleRequest],
    core_session: DbSession,
) -> RoleRead:
    return await service.update_role(core_session, project_id, role_id, data)


@delete("/{role_id:int}", opt=MANAGE_ROLES)
async def delete_role(project_id: PathProjectId, role_id: PathProjectRoleId, core_session: DbSession) -> None:
    await service.delete_role(core_session, project_id, role_id)


router = Router(
    path="/projects/{project_id:int}/roles",
    route_handlers=[list_roles, create_role, update_role, delete_role],
    guards=[require_permission],
    tags=["Project roles"],
)
