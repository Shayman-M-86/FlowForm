"""Project members: every operation requires the project's manage-members permission."""

from litestar import Request, Router, delete, get, patch
from litestar.datastructures import State
from litestar.params import JSONBody

from app.api.guards import PERMISSIONS, require_permission
from app.database.sessions import DbSession
from app.features.project_members import service
from app.features.project_members.schemas import MemberRead, UpdateMemberRequest
from app.models.schema.types import PathMembershipId, PathProjectId, UserId

MANAGE_MEMBERS = {"permission": PERMISSIONS.project.manage_members}


@get(opt=MANAGE_MEMBERS)
async def list_members(project_id: PathProjectId, core_session: DbSession) -> list[MemberRead]:
    return await service.list_members(core_session, project_id)


@patch("/{membership_id:int}", opt=MANAGE_MEMBERS)
async def update_member(
    project_id: PathProjectId,
    membership_id: PathMembershipId,
    data: JSONBody[UpdateMemberRequest],
    request: Request[UserId, dict, State],
    core_session: DbSession,
) -> MemberRead:
    return await service.update_member(core_session, request.user, project_id, membership_id, data)


@delete("/{membership_id:int}", opt=MANAGE_MEMBERS)
async def remove_member(
    project_id: PathProjectId,
    membership_id: PathMembershipId,
    request: Request[UserId, dict, State],
    core_session: DbSession,
) -> None:
    await service.remove_member(core_session, request.user, project_id, membership_id)


router = Router(
    path="/projects/{project_id:int}/members",
    route_handlers=[list_members, update_member, remove_member],
    guards=[require_permission],
    tags=["Project members"],
)
