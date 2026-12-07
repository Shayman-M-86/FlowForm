"""Account invitations: the acting user's own invitations. Previewing by token
is public, so the invitation page can show it before the invitee signs in."""

from litestar import Request, Router, get, post
from litestar.datastructures import State
from litestar.di import NamedDependency

from app.api.guards import require_user
from app.database.sessions import DbSession
from app.features.account_invitations import service
from app.features.account_invitations.schemas import InvitationPreview, MembershipRead, MyInvitationRead
from app.features.account_invitations.service import AccountInvitationService
from app.models.schema.types import PathInvitationId, PathInvitationToken, UserId


@get()
async def list_invitations(
    request: Request[UserId, dict, State], core_session: DbSession, account_invitation_service: NamedDependency[AccountInvitationService]
) -> list[MyInvitationRead]:
    """The pending invitations addressed to the acting user's email, oldest first."""
    return await account_invitation_service.list_invitations(core_session, request.user)


@post("/{invitation_id:int}/accept", status_code=200)
async def accept_invitation(
    invitation_id: PathInvitationId,
    request: Request[UserId, dict, State],
    core_session: DbSession,
    account_invitation_service: NamedDependency[AccountInvitationService],
) -> MembershipRead:
    return await account_invitation_service.accept_invitation(core_session, request.user, invitation_id)


@post("/{invitation_id:int}/decline", status_code=204)
async def decline_invitation(
    invitation_id: PathInvitationId,
    request: Request[UserId, dict, State],
    core_session: DbSession,
    account_invitation_service: NamedDependency[AccountInvitationService],
) -> None:
    await account_invitation_service.decline_invitation(core_session, request.user, invitation_id)


@post("/resolve/{token:str}/accept", status_code=200)
async def accept_invitation_by_token(
    token: PathInvitationToken,
    request: Request[UserId, dict, State],
    core_session: DbSession,
    account_invitation_service: NamedDependency[AccountInvitationService],
) -> MembershipRead:
    """Accept through the emailed link; this also marks the user's email verified."""
    return await account_invitation_service.accept_invitation_by_token(core_session, request.user, token)


@get("/resolve/{token:str}")
async def preview_invitation(token: PathInvitationToken, core_session: DbSession) -> InvitationPreview:
    return await service.preview_invitation(core_session, token)


router = Router(
    path="/account/invitations",
    route_handlers=[list_invitations, accept_invitation, decline_invitation, accept_invitation_by_token],
    guards=[require_user],
    tags=["Account invitations"],
)

public_router = Router(
    path="/account/invitations",
    route_handlers=[preview_invitation],
    tags=["Account invitations"],
    opt={"exclude_from_auth": True},
)
