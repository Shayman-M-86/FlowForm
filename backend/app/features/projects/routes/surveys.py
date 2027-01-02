"""Survey roles, which the project defines, and members' roles on individual
surveys. Survey roles require the project's manage-roles permission; assigning
them, its manage-members permission."""

from litestar import Router, delete, get, patch, post, put
from litestar.params import JSONBody

from app.api.guards import PERMISSIONS, require_permission
from app.database.native import DbConnection
from app.features.projects.schemas import (
    CreateSurveyRoleRequest,
    SetSurveyRoleRequest,
    SurveyAssignmentResponse,
    SurveyMemberResponse,
    SurveyRoleResponse,
    UpdateSurveyRoleRequest,
)
from app.features.projects.services import members, roles
from app.models.schema.types import PathMembershipId, PathProjectId, PathSurveyId, PathSurveyRoleId

MANAGE_MEMBERS = {"permission": PERMISSIONS.project.manage_members}
MANAGE_ROLES = {"permission": PERMISSIONS.project.manage_roles}


ROUTE = "/projects/{project_id:int}"


@get(ROUTE + "/survey-roles", opt=MANAGE_ROLES)
async def list_roles(project_id: PathProjectId, core_conn: DbConnection) -> list[SurveyRoleResponse]:
    return await roles.list_survey_roles(core_conn, project_id)


@post(ROUTE + "/survey-roles", opt=MANAGE_ROLES)
async def create_role(project_id: PathProjectId, data: JSONBody[CreateSurveyRoleRequest], core_conn: DbConnection) -> SurveyRoleResponse:
    return await roles.create_survey_role(core_conn, project_id, data)


@patch(ROUTE + "/survey-roles/{role_id:int}", opt=MANAGE_ROLES)
async def update_role(
    project_id: PathProjectId, role_id: PathSurveyRoleId, data: JSONBody[UpdateSurveyRoleRequest], core_conn: DbConnection
) -> SurveyRoleResponse:
    return await roles.update_survey_role(core_conn, project_id, role_id, data)


@delete(ROUTE + "/survey-roles/{role_id:int}", opt=MANAGE_ROLES)
async def delete_role(project_id: PathProjectId, role_id: PathSurveyRoleId, core_conn: DbConnection) -> None:
    await roles.delete_survey_role(core_conn, project_id, role_id)


survey_role_router = Router(
    path="",
    route_handlers=[list_roles, create_role, update_role, delete_role],
    guards=[require_permission],
    tags=["Survey roles"],
)


@get(ROUTE + "/survey-assignments", opt=MANAGE_MEMBERS)
async def list_project_assignments(project_id: PathProjectId, core_conn: DbConnection) -> list[SurveyAssignmentResponse]:
    """Survey role assignments across the project, without duplicating member details."""
    return await members.list_project_assignments(core_conn, project_id)


@get(ROUTE + "/surveys/{survey_id:int}/members", opt=MANAGE_MEMBERS)
async def list_members(project_id: PathProjectId, survey_id: PathSurveyId, core_conn: DbConnection) -> list[SurveyMemberResponse]:
    """The members holding a role on the survey, earliest assigned first."""
    return await members.list_survey_members(core_conn, project_id, survey_id)


@put(ROUTE + "/surveys/{survey_id:int}/members/{membership_id:int}", opt=MANAGE_MEMBERS)
async def set_role(
    project_id: PathProjectId,
    survey_id: PathSurveyId,
    membership_id: PathMembershipId,
    data: JSONBody[SetSurveyRoleRequest],
    core_conn: DbConnection,
) -> SurveyMemberResponse:
    """Give the member this role on the survey, replacing any role it held there."""
    return await members.set_survey_role(core_conn, project_id, survey_id, membership_id, data)


@delete(ROUTE + "/surveys/{survey_id:int}/members/{membership_id:int}", opt=MANAGE_MEMBERS)
async def remove_role(project_id: PathProjectId, survey_id: PathSurveyId, membership_id: PathMembershipId, core_conn: DbConnection) -> None:
    await members.remove_survey_role(core_conn, project_id, survey_id, membership_id)


survey_member_router = Router(
    path="",
    route_handlers=[list_project_assignments, list_members, set_role, remove_role],
    guards=[require_permission],
    tags=["Survey members"],
)
