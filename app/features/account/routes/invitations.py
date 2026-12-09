"""Account invitations: the acting user's own invitations. Previewing by token
is public, so the invitation page can show it before the invitee signs in."""

from litestar import Request, Router, get, post
from litestar.datastructures import State

from app.api.guards import require_user
from app.api.services import Service
from app.database.sessions import DbSession
from app.features.account.schemas import InvitationPreviewResponse, MembershipResponse, MyInvitationResponse
from app.features.account.services import invitations as service
from app.features.account.services.invitations import AccountInvitationService
from app.models.schema.types import PathInvitationId, PathInvitationToken, UserId

ROUTE = "/account/invitations"


@get(ROUTE)
async def list_invitations(
    request: Request[UserId, dict, State], core_session: DbSession, account_invitation_service: Service[AccountInvitationService]
) -> list[MyInvitationResponse]:
    """The pending invitations addressed to the acting user's email, oldest first."""
    return await account_invitation_service.list_invitations(core_session, request.user)


@post(ROUTE + "/{invitation_id:int}/accept", status_code=200)
async def accept_invitation(
    invitation_id: PathInvitationId,
    request: Request[UserId, dict, State],
    core_session: DbSession,
    account_invitation_service: Service[AccountInvitationService],
) -> MembershipResponse:
    return await account_invitation_service.accept_invitation(core_session, request.user, invitation_id)


@post(ROUTE + "/{invitation_id:int}/decline", status_code=204)
async def decline_invitation(
    invitation_id: PathInvitationId,
    request: Request[UserId, dict, State],
    core_session: DbSession,
    account_invitation_service: Service[AccountInvitationService],
) -> None:
    await account_invitation_service.decline_invitation(core_session, request.user, invitation_id)


@post(ROUTE + "/resolve/{token:str}/accept", status_code=200)
async def accept_invitation_by_token(
    token: PathInvitationToken,
    request: Request[UserId, dict, State],
    core_session: DbSession,
    account_invitation_service: Service[AccountInvitationService],
) -> MembershipResponse:
    """Accept through the emailed link; this also marks the user's email verified."""
    return await account_invitation_service.accept_invitation_by_token(core_session, request.user, token)


@get(ROUTE + "/resolve/{token:str}")
async def preview_invitation(token: PathInvitationToken, core_session: DbSession) -> InvitationPreviewResponse:
    return await service.preview_invitation(core_session, token)


invitation_router = Router(
    path="",
    route_handlers=[list_invitations, accept_invitation, decline_invitation, accept_invitation_by_token],
    guards=[require_user],
    tags=["Account invitations"],
)

public_invitation_router = Router(
    path="",
    route_handlers=[preview_invitation],
    tags=["Account invitations"],
    opt={"exclude_from_auth": True},
)
