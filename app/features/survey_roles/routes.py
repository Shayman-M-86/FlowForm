"""Survey roles: every operation requires the project's manage-roles permission."""

from litestar import Router, delete, get, patch, post
from litestar.params import JSONBody

from app.api.guards import PERMISSIONS, require_permission
from app.database.sessions import DbSession
from app.features.survey_roles import service
from app.features.survey_roles.schemas import CreateSurveyRoleRequest, SurveyRoleRead, UpdateSurveyRoleRequest
from app.models.schema.types import PathProjectId, PathSurveyRoleId

MANAGE_ROLES = {"permission": PERMISSIONS.project.manage_roles}


@get(opt=MANAGE_ROLES)
async def list_roles(project_id: PathProjectId, core_session: DbSession) -> list[SurveyRoleRead]:
    return await service.list_roles(core_session, project_id)


@post(opt=MANAGE_ROLES)
async def create_role(project_id: PathProjectId, data: JSONBody[CreateSurveyRoleRequest], core_session: DbSession) -> SurveyRoleRead:
    return await service.create_role(core_session, project_id, data)


@patch("/{role_id:int}", opt=MANAGE_ROLES)
async def update_role(
    project_id: PathProjectId, role_id: PathSurveyRoleId, data: JSONBody[UpdateSurveyRoleRequest], core_session: DbSession
) -> SurveyRoleRead:
    return await service.update_role(core_session, project_id, role_id, data)


@delete("/{role_id:int}", opt=MANAGE_ROLES)
async def delete_role(project_id: PathProjectId, role_id: PathSurveyRoleId, core_session: DbSession) -> None:
    await service.delete_role(core_session, project_id, role_id)


router = Router(
    path="/projects/{project_id:int}/survey-roles",
    route_handlers=[list_roles, create_role, update_role, delete_role],
    guards=[require_permission],
    tags=["Survey roles"],
)
