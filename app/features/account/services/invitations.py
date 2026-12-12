"""Account invitation workflows: the invitee's side of project invitations.

An invitation belongs to the user whose email it is addressed to. Through their
inbox (by invitation id) the user must have a verified email, or anyone could
sign up with someone else's address and act on their invitations. FlowForm's
record of that (``users.email_verified``) is set at provisioning, so when it
says no, Auth0 is asked about the same address and a yes is recorded.

Through the emailed link (by token), holding the token proves the mailbox, so
accepting that way also records the email verified, and after the commit tells
Auth0 too (best effort).

Only a pending invitation is accepted or declined. Accepting makes the user a
member with the invitation's role; the role is always a custom role of the
project, since sending refuses the Owner role and deleting a role clears it.
"""

from sqlalchemy.ext.asyncio import AsyncSession

from app.api.services import FeatureService
from app.features.account import repository
from app.features.account.errors import (
    AccountNotFoundError,
    EmailNotVerifiedError,
    InvitationUnavailableError,
)
from app.features.account.schemas import InvitationPreviewResponse, MembershipResponse, MyInvitationResponse
from app.helpers import require, token_hash
from app.integrations.auth0.management import Auth0Management
from app.models.schema.types import Email, InvitationId, UserId
from app.repositories import users


async def join(session: AsyncSession, user_id: UserId, email: Email, invitation_id: InvitationId) -> MembershipResponse:
    invitation = require(
        await repository.accept_pending(session, user_id, email, invitation_id),
        InvitationUnavailableError,
    )
    return await repository.insert_membership(session, user_id, invitation)


async def preview_invitation(session: AsyncSession, token: str) -> InvitationPreviewResponse:
    """Any invitation, whatever its status, to anyone holding its token."""
    return require(await repository.get_preview(session, token_hash(token)), InvitationUnavailableError)


class AccountInvitationService(FeatureService):
    dependency_key = "account_invitation_service"

    def __init__(self, auth0: Auth0Management) -> None:
        self.auth0 = auth0

    async def verified_email(self, session: AsyncSession, user_id: UserId) -> Email:
        account = require(await users.get_identity(session, user_id), EmailNotVerifiedError)
        if not account.email_verified:
            identity = await self.auth0.get_email(account.auth0_user_id)
            if not identity.verified or (identity.email or "").casefold() != account.email.casefold():
                raise EmailNotVerifiedError
            await users.set_email_verified(session, user_id, account.email)
        return account.email

    async def list_invitations(self, session: AsyncSession, user_id: UserId) -> list[MyInvitationResponse]:
        async with session.begin():
            email = await self.verified_email(session, user_id)
            return await repository.list_pending(session, email)

    async def accept_invitation(self, session: AsyncSession, user_id: UserId, invitation_id: InvitationId) -> MembershipResponse:
        async with session.begin():
            email = await self.verified_email(session, user_id)
            return await join(session, user_id, email, invitation_id)

    async def decline_invitation(self, session: AsyncSession, user_id: UserId, invitation_id: InvitationId) -> None:
        async with session.begin():
            email = await self.verified_email(session, user_id)
            if not await repository.decline_pending(session, email, invitation_id):
                raise InvitationUnavailableError

    async def accept_invitation_by_token(self, session: AsyncSession, user_id: UserId, token: str) -> MembershipResponse:
        async with session.begin():
            invitation_id = require(await repository.find_by_token(session, token_hash(token)), InvitationUnavailableError)
            account = require(await users.get_identity(session, user_id), AccountNotFoundError)
            membership = await join(session, user_id, account.email, invitation_id)
            await users.set_email_verified(session, user_id, account.email)
        await self.auth0.mark_email_verified(account.auth0_user_id, account.email)
        return membership
