"""Project invitation workflows. An invitation is sent by email to an address
that is not yet a member and has no other pending invitation to the project. It
may carry a custom role of the project, never the Owner role. Only a pending
invitation can be revoked.

The emailed link carries a random token; only its SHA-256 hash is stored.
"""

from hashlib import sha256
from secrets import token_urlsafe

from asyncpg import Connection

from app.api.services import FeatureService
from app.capabilities.email.service import EmailService
from app.features.projects.errors import (
    InvitationAlreadyPendingError,
    InvitationNotFoundError,
    InvitationNotRevocableError,
    InviteeAlreadyMemberError,
    OwnerRoleNotAssignableError,
    ProjectNotFoundError,
    ProjectRoleNotFoundError,
)
from app.features.projects.repositories import invitations as repository
from app.features.projects.schemas import InvitationResponse, SendInvitationRequest
from app.helpers import require
from app.models.schema.types import InvitationId, ProjectId, UserId


def check_send_facts(facts: repository.SendFacts | None, data: SendInvitationRequest) -> repository.SendFacts:
    """The facts, when they allow sending; otherwise the rule they break."""
    if facts is None:
        raise ProjectNotFoundError
    if facts.is_member:
        raise InviteeAlreadyMemberError
    if data.role_id is not None and facts.role_is_system is None:
        raise ProjectRoleNotFoundError
    if facts.role_is_system:
        raise OwnerRoleNotAssignableError
    return facts


class InvitationService(FeatureService):
    dependency_key = "invitation_service"

    def __init__(self, email: EmailService, site_url: str) -> None:
        self.email = email
        self.accept_url = f"{site_url.rstrip('/')}/invitations/"

    async def list_invitations(self, conn: Connection, project_id: ProjectId) -> list[InvitationResponse]:
        return await repository.list_pending(conn, project_id)

    async def send_invitation(self, conn: Connection, user_id: UserId, project_id: ProjectId, data: SendInvitationRequest) -> InvitationResponse:
        """The email is sent before the transaction commits: an invitation that
        could not be emailed is not kept, so the request can simply be retried."""
        token = token_urlsafe(32)
        async with conn.transaction():
            facts = check_send_facts(await repository.get_send_facts(conn, project_id, data), data)
            invitation = require(
                await repository.insert_invitation(conn, user_id, project_id, data, sha256(token.encode()).hexdigest()),
                InvitationAlreadyPendingError,
            )
            await self.email_invitation(invitation, facts.project_name, token)
            return invitation

    async def email_invitation(self, invitation: InvitationResponse, project_name: str, token: str) -> None:
        await self.email.send(
            to=invitation.email,
            subject=f"You've been invited to {project_name}",
            template="project_member_invite",
            recipient_name=None,
            inviter_name=invitation.invited_by_name,
            project_name=project_name,
            invite_url=self.accept_url + token,
            expires_at=None,
        )

    async def revoke_invitation(self, conn: Connection, project_id: ProjectId, invitation_id: InvitationId) -> None:
        async with conn.transaction():
            revoked = require(await repository.revoke_pending(conn, project_id, invitation_id), InvitationNotFoundError)
            if not revoked:
                raise InvitationNotRevocableError
