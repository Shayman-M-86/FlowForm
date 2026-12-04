"""Project invitation workflows. An invitation is sent by email to an address
that is not yet a member and has no other pending invitation to the project. It
may carry a custom role of the project, never the Owner role. Only a pending
invitation can be revoked.

The emailed link carries a random token; only its SHA-256 hash is stored.
"""

from hashlib import sha256
from secrets import token_urlsafe

from sqlalchemy import Row
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.services import FeatureService
from app.capabilities.email.service import EmailService
from app.features.project_invitations import repository
from app.features.project_invitations.errors import (
    AlreadyMemberError,
    InvitationAlreadyPendingError,
    InvitationNotFoundError,
    InvitationNotPendingError,
    InvitationProjectNotFoundError,
    InvitationRoleNotFoundError,
    OwnerRoleNotAssignableError,
)
from app.features.project_invitations.schemas import InvitationRead, SendInvitationRequest
from app.models.schema.types import InvitationId, ProjectId, UserId


def hash_token(token: str) -> str:
    return sha256(token.encode()).hexdigest()


def check_send_facts(facts: Row | None, data: SendInvitationRequest) -> Row:
    """The facts, when they allow sending; otherwise the rule they break."""
    if facts is None:
        raise InvitationProjectNotFoundError
    if facts.is_member:
        raise AlreadyMemberError
    if data.role_id is not None and facts.role_is_system is None:
        raise InvitationRoleNotFoundError
    if facts.role_is_system:
        raise OwnerRoleNotAssignableError
    return facts


class InvitationService(FeatureService):
    dependency_key = "invitation_service"

    def __init__(self, email: EmailService, site_url: str) -> None:
        self.email = email
        self.accept_url = f"{site_url.rstrip('/')}/invitations/"

    async def list_invitations(self, session: AsyncSession, project_id: ProjectId) -> list[InvitationRead]:
        return await repository.list_pending(session, project_id)

    async def send_invitation(self, session: AsyncSession, user_id: UserId, project_id: ProjectId, data: SendInvitationRequest) -> InvitationRead:
        """The email is sent before the transaction commits: an invitation that
        could not be emailed is not kept, so the request can simply be retried."""
        token = token_urlsafe(32)
        async with session.begin():
            facts = check_send_facts(await repository.get_send_facts(session, project_id, data), data)
            invitation = await repository.insert_invitation(session, user_id, project_id, data, hash_token(token))
            if invitation is None:
                raise InvitationAlreadyPendingError
            await self.email_invitation(invitation, facts.project_name, token)
            return invitation

    async def email_invitation(self, invitation: InvitationRead, project_name: str, token: str) -> None:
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

    async def revoke_invitation(self, session: AsyncSession, project_id: ProjectId, invitation_id: InvitationId) -> None:
        async with session.begin():
            revoked = await repository.revoke_pending(session, project_id, invitation_id)
            if revoked is None:
                raise InvitationNotFoundError
            if not revoked:
                raise InvitationNotPendingError
