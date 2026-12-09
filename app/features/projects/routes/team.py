"""Project members and invitations: every operation requires the project's
manage-members permission."""

from litestar import Request, Router, delete, get, patch, post
from litestar.datastructures import State
from litestar.di import NamedDependency
from litestar.params import JSONBody

from app.api.guards import PERMISSIONS, require_permission
from app.database.sessions import DbSession
from app.features.projects.schemas import InvitationRead, MemberRead, SendInvitationRequest, UpdateMemberRequest
from app.features.projects.services import members
from app.features.projects.services.invitations import InvitationService
from app.models.schema.types import PathInvitationId, PathMembershipId, PathProjectId, UserId

MANAGE_MEMBERS = {"permission": PERMISSIONS.project.manage_members}


ROUTE = "/projects/{project_id:int}"


@get(ROUTE + "/members", opt=MANAGE_MEMBERS)
async def list_members(project_id: PathProjectId, core_session: DbSession) -> list[MemberRead]:
    return await members.list_members(core_session, project_id)


@patch(ROUTE + "/members/{membership_id:int}", opt=MANAGE_MEMBERS)
async def update_member(
    project_id: PathProjectId,
    membership_id: PathMembershipId,
    data: JSONBody[UpdateMemberRequest],
    request: Request[UserId, dict, State],
    core_session: DbSession,
) -> MemberRead:
    return await members.update_member(core_session, request.user, project_id, membership_id, data)


@delete(ROUTE + "/members/{membership_id:int}", opt=MANAGE_MEMBERS)
async def remove_member(
    project_id: PathProjectId,
    membership_id: PathMembershipId,
    request: Request[UserId, dict, State],
    core_session: DbSession,
) -> None:
    await members.remove_member(core_session, request.user, project_id, membership_id)


member_router = Router(
    path="",
    route_handlers=[list_members, update_member, remove_member],
    guards=[require_permission],
    tags=["Project members"],
)


@get(ROUTE + "/invitations", opt=MANAGE_MEMBERS)
async def list_invitations(
    project_id: PathProjectId, core_session: DbSession, invitation_service: NamedDependency[InvitationService]
) -> list[InvitationRead]:
    """The project's pending invitations, oldest first."""
    return await invitation_service.list_invitations(core_session, project_id)


@post(ROUTE + "/invitations", opt=MANAGE_MEMBERS)
async def send_invitation(
    project_id: PathProjectId,
    data: JSONBody[SendInvitationRequest],
    request: Request[UserId, dict, State],
    core_session: DbSession,
    invitation_service: NamedDependency[InvitationService],
) -> InvitationRead:
    return await invitation_service.send_invitation(core_session, request.user, project_id, data)


@delete(ROUTE + "/invitations/{invitation_id:int}", opt=MANAGE_MEMBERS)
async def revoke_invitation(
    project_id: PathProjectId,
    invitation_id: PathInvitationId,
    core_session: DbSession,
    invitation_service: NamedDependency[InvitationService],
) -> None:
    await invitation_service.revoke_invitation(core_session, project_id, invitation_id)


invitation_router = Router(
    path="",
    route_handlers=[list_invitations, send_invitation, revoke_invitation],
    guards=[require_permission],
    tags=["Project invitations"],
)
