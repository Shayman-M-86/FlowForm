"""Project invitations: every operation requires the project's manage-members permission."""

from litestar import Request, Router, delete, get, post
from litestar.datastructures import State
from litestar.di import NamedDependency
from litestar.params import JSONBody

from app.api.guards import PERMISSIONS, require_permission
from app.database.sessions import DbSession
from app.features.project_invitations.schemas import InvitationRead, SendInvitationRequest
from app.features.project_invitations.service import InvitationService
from app.models.schema.types import PathInvitationId, PathProjectId, UserId

MANAGE_MEMBERS = {"permission": PERMISSIONS.project.manage_members}


@get(opt=MANAGE_MEMBERS)
async def list_invitations(
    project_id: PathProjectId, core_session: DbSession, invitation_service: NamedDependency[InvitationService]
) -> list[InvitationRead]:
    """The project's pending invitations, oldest first."""
    return await invitation_service.list_invitations(core_session, project_id)


@post(opt=MANAGE_MEMBERS)
async def send_invitation(
    project_id: PathProjectId,
    data: JSONBody[SendInvitationRequest],
    request: Request[UserId, dict, State],
    core_session: DbSession,
    invitation_service: NamedDependency[InvitationService],
) -> InvitationRead:
    return await invitation_service.send_invitation(core_session, request.user, project_id, data)


@delete("/{invitation_id:int}", opt=MANAGE_MEMBERS)
async def revoke_invitation(
    project_id: PathProjectId,
    invitation_id: PathInvitationId,
    core_session: DbSession,
    invitation_service: NamedDependency[InvitationService],
) -> None:
    await invitation_service.revoke_invitation(core_session, project_id, invitation_id)


router = Router(
    path="/projects/{project_id:int}/invitations",
    route_handlers=[list_invitations, send_invitation, revoke_invitation],
    guards=[require_permission],
    tags=["Project invitations"],
)
