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

from hashlib import sha256

from sqlalchemy import Row
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.services import FeatureService
from app.features.account_invitations import repository
from app.features.account_invitations.errors import (
    AlreadyMemberError,
    EmailNotVerifiedError,
    InvitationAccountNotFoundError,
    InvitationNotFoundError,
    InvitationNotPendingError,
)
from app.features.account_invitations.schemas import InvitationPreview, MembershipRead, MyInvitationRead
from app.integrations.auth0.management import Auth0Management
from app.models.schema.types import Email, InvitationId, UserId
from app.repositories import users


def token_hash(token: str) -> str:
    """How project_invitations stores the emailed token: its SHA-256 hex digest."""
    return sha256(token.encode()).hexdigest()


async def get_account(session: AsyncSession, user_id: UserId) -> Row:
    account = await users.get_identity(session, user_id)
    if account is None:
        raise InvitationAccountNotFoundError
    return account


async def not_acted_on(session: AsyncSession, email: Email, invitation_id: InvitationId) -> Exception:
    """Why the user's invitation could not be accepted or declined."""
    if await repository.get_status(session, email, invitation_id) is None:
        return InvitationNotFoundError()
    return InvitationNotPendingError()


async def join(session: AsyncSession, user_id: UserId, email: Email, invitation_id: InvitationId) -> MembershipRead:
    invitation = await repository.accept_pending(session, user_id, email, invitation_id)
    if invitation is None:
        raise await not_acted_on(session, email, invitation_id)
    membership = await repository.insert_membership(session, user_id, invitation)
    if membership is None:
        raise AlreadyMemberError
    return membership


async def preview_invitation(session: AsyncSession, token: str) -> InvitationPreview:
    """Any invitation, whatever its status, to anyone holding its token."""
    invitation = await repository.get_preview(session, token_hash(token))
    if invitation is None:
        raise InvitationNotFoundError
    return invitation


class AccountInvitationService(FeatureService):
    dependency_key = "account_invitation_service"

    def __init__(self, auth0: Auth0Management) -> None:
        self.auth0 = auth0

    async def verified_email(self, session: AsyncSession, user_id: UserId) -> Email:
        account = await users.get_identity(session, user_id)
        if account is None:
            raise EmailNotVerifiedError
        if not account.email_verified:
            identity = await self.auth0.get_email(account.auth0_user_id)
            if not identity.verified or (identity.email or "").casefold() != account.email.casefold():
                raise EmailNotVerifiedError
            await users.set_email_verified(session, user_id, account.email)
        return account.email

    async def list_invitations(self, session: AsyncSession, user_id: UserId) -> list[MyInvitationRead]:
        async with session.begin():
            email = await self.verified_email(session, user_id)
            return await repository.list_pending(session, email)

    async def accept_invitation(self, session: AsyncSession, user_id: UserId, invitation_id: InvitationId) -> MembershipRead:
        async with session.begin():
            email = await self.verified_email(session, user_id)
            return await join(session, user_id, email, invitation_id)

    async def decline_invitation(self, session: AsyncSession, user_id: UserId, invitation_id: InvitationId) -> None:
        async with session.begin():
            email = await self.verified_email(session, user_id)
            if not await repository.decline_pending(session, email, invitation_id):
                raise await not_acted_on(session, email, invitation_id)

    async def accept_invitation_by_token(self, session: AsyncSession, user_id: UserId, token: str) -> MembershipRead:
        async with session.begin():
            invitation_id = await repository.find_by_token(session, token_hash(token))
            if invitation_id is None:
                raise InvitationNotFoundError
            account = await get_account(session, user_id)
            membership = await join(session, user_id, account.email, invitation_id)
            await users.set_email_verified(session, user_id, account.email)
        await self.auth0.mark_email_verified(account.auth0_user_id, account.email)
        return membership
