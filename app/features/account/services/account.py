"""Account workflows: provisioning a user on first sign-in, and the acting user's
changes to their own account, in FlowForm and Auth0."""

from sqlalchemy import Row
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.services import FeatureService
from app.features.account import repository
from app.features.account.errors import AccountNotFoundError, AccountOwnsProjectsError
from app.features.account.schemas import (
    ChangeEmailRequest,
    ChangeUsernameRequest,
    EmailVerificationResponse,
    PasswordChangeTicketResponse,
    ProfileResponse,
    ProvisionedUserResponse,
    ProvisionUserRequest,
    UpdateProfileRequest,
)
from app.integrations.auth0.management import Auth0Management
from app.models.schema.responses import from_row
from app.models.schema.types import UserId
from app.repositories import users


async def provision_user(session: AsyncSession, user: ProvisionUserRequest) -> ProvisionedUserResponse:
    async with session.begin():
        user_id = await repository.create_or_get_user(session, user)
    return ProvisionedUserResponse(user_id=user_id)


class AccountService(FeatureService):
    """Auth0 and PostgreSQL cannot commit together. Where both change, the local
    write runs first inside the transaction, then the Auth0 call, then the commit:
    an Auth0 failure rolls the local write back, leaving both as they were, so
    only a failed commit after Auth0 succeeded can leave them apart. Retrying then
    repairs it: setting the same email or name again, or deleting an identity
    already gone, succeeds in Auth0. Provisioning only inserts, so a later sign-in
    does not repair a mismatch.

    The local write takes the user's row lock, which is held across the Auth0
    call; only the user's own concurrent account changes wait for it.
    """

    dependency_key = "account_service"

    def __init__(self, auth0: Auth0Management) -> None:
        self.auth0 = auth0

    async def get_account(self, session: AsyncSession, user_id: UserId) -> Row:
        account = await repository.get_account(session, user_id)
        if account is None:
            raise AccountNotFoundError
        return account

    async def get_profile(self, session: AsyncSession, user_id: UserId) -> ProfileResponse:
        return from_row(ProfileResponse, await self.get_account(session, user_id))

    async def update_profile(self, session: AsyncSession, user_id: UserId, data: UpdateProfileRequest) -> ProfileResponse:
        async with session.begin():
            account = await self.get_account(session, user_id)
            if data.display_name is not None:
                await repository.set_display_name(session, user_id, data.display_name)
            await self.auth0.update_profile(account.auth0_user_id, name=data.display_name, nickname=data.nickname, picture=data.picture)
            return from_row(ProfileResponse, await self.get_account(session, user_id))

    async def change_email(self, session: AsyncSession, user_id: UserId, data: ChangeEmailRequest) -> None:
        """The new address is unverified, here and in Auth0, which emails it a
        verification link. The user's current address is a no-op."""
        email = data.email.lower()
        async with session.begin():
            account = await self.get_account(session, user_id)
            if email == account.email.lower():
                return
            await repository.change_email(session, user_id, email)
            await self.auth0.change_email(account.auth0_user_id, email)

    async def change_username(self, session: AsyncSession, user_id: UserId, data: ChangeUsernameRequest) -> None:
        account = await self.get_account(session, user_id)
        await self.auth0.change_username(account.auth0_user_id, data.username)

    async def change_password(self, session: AsyncSession, user_id: UserId) -> PasswordChangeTicketResponse:
        account = await self.get_account(session, user_id)
        return PasswordChangeTicketResponse(ticket_url=await self.auth0.password_change_url(account.auth0_user_id))

    async def clear_mfa(self, session: AsyncSession, user_id: UserId) -> None:
        account = await self.get_account(session, user_id)
        await self.auth0.remove_mfa_authenticators(account.auth0_user_id)

    async def resend_verification(self, session: AsyncSession, user_id: UserId) -> None:
        account = await self.get_account(session, user_id)
        await self.auth0.send_verification_email(account.auth0_user_id)

    async def check_verification(self, session: AsyncSession, user_id: UserId) -> EmailVerificationResponse:
        """Ask Auth0 when FlowForm's record says unverified, and record a verified answer."""
        async with session.begin():
            account = await users.get_identity(session, user_id)
            if account is None:
                return EmailVerificationResponse(email_verified=False)
            if account.email_verified:
                return EmailVerificationResponse(email_verified=True)
            identity = await self.auth0.get_email(account.auth0_user_id)
            verified = identity.verified and (identity.email or "").casefold() == account.email.casefold()
            if verified:
                await users.set_email_verified(session, user_id, account.email)
            return EmailVerificationResponse(email_verified=verified)

    async def delete_account(self, session: AsyncSession, user_id: UserId) -> None:
        """Refused while the user owns a project, which would be left without an
        owner. The Auth0 identity is deleted before the commit."""
        async with session.begin():
            account = await self.get_account(session, user_id)
            if await repository.owns_projects(session, user_id):
                raise AccountOwnsProjectsError
            await repository.delete_user(session, user_id)
            await self.auth0.delete_user(account.auth0_user_id)
