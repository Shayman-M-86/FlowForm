"""Survey members: every operation requires the project's manage-members permission."""

from litestar import Router, delete, get, put
from litestar.params import JSONBody

from app.api.guards import PERMISSIONS, require_permission
from app.database.sessions import DbSession
from app.features.survey_members import service
from app.features.survey_members.schemas import SetSurveyRoleRequest, SurveyMemberRead
from app.models.schema.types import PathMembershipId, PathProjectId, PathSurveyId

MANAGE_MEMBERS = {"permission": PERMISSIONS.project.manage_members}


@get(opt=MANAGE_MEMBERS)
async def list_members(project_id: PathProjectId, survey_id: PathSurveyId, core_session: DbSession) -> list[SurveyMemberRead]:
    """The members holding a role on the survey, earliest assigned first."""
    return await service.list_members(core_session, project_id, survey_id)


@put("/{membership_id:int}", opt=MANAGE_MEMBERS)
async def set_role(
    project_id: PathProjectId,
    survey_id: PathSurveyId,
    membership_id: PathMembershipId,
    data: JSONBody[SetSurveyRoleRequest],
    core_session: DbSession,
) -> SurveyMemberRead:
    """Give the member this role on the survey, replacing any role it held there."""
    return await service.set_role(core_session, project_id, survey_id, membership_id, data)


@delete("/{membership_id:int}", opt=MANAGE_MEMBERS)
async def remove_role(project_id: PathProjectId, survey_id: PathSurveyId, membership_id: PathMembershipId, core_session: DbSession) -> None:
    await service.remove_role(core_session, project_id, survey_id, membership_id)


router = Router(
    path="/projects/{project_id:int}/surveys/{survey_id:int}/members",
    route_handlers=[list_members, set_role, remove_role],
    guards=[require_permission],
    tags=["Survey members"],
)
