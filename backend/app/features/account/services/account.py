"""Account workflows: provisioning a user on first sign-in, and the acting user's
changes to their own account, in FlowForm and Auth0."""

from asyncpg import Connection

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
from app.helpers import require
from app.integrations.auth0.management import Auth0Management
from app.models.schema.types import UserId
from app.repositories import users


async def provision_user(conn: Connection, user: ProvisionUserRequest) -> ProvisionedUserResponse:
    async with conn.transaction():
        user_id = await repository.create_or_get_user(conn, user)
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

    async def get_account(self, conn: Connection, user_id: UserId) -> repository.Account:
        return require(await repository.get_account(conn, user_id), AccountNotFoundError)

    async def get_profile(self, conn: Connection, user_id: UserId) -> ProfileResponse:
        account = await self.get_account(conn, user_id)
        return ProfileResponse(account.id, account.email, account.display_name, account.email_verified)

    async def update_profile(self, conn: Connection, user_id: UserId, data: UpdateProfileRequest) -> ProfileResponse:
        async with conn.transaction():
            account = await self.get_account(conn, user_id)
            if data.display_name is not None:
                await repository.set_display_name(conn, user_id, data.display_name)
            await self.auth0.update_profile(account.auth0_user_id, name=data.display_name, nickname=data.nickname, picture=data.picture)
            return await self.get_profile(conn, user_id)

    async def change_email(self, conn: Connection, user_id: UserId, data: ChangeEmailRequest) -> None:
        """The new address is unverified, here and in Auth0, which emails it a
        verification link. The user's current address is a no-op."""
        email = data.email.lower()
        async with conn.transaction():
            account = await self.get_account(conn, user_id)
            if email == account.email.lower():
                return
            await repository.change_email(conn, user_id, email)
            await self.auth0.change_email(account.auth0_user_id, email)

    async def change_username(self, conn: Connection, user_id: UserId, data: ChangeUsernameRequest) -> None:
        account = await self.get_account(conn, user_id)
        await self.auth0.change_username(account.auth0_user_id, data.username)

    async def change_password(self, conn: Connection, user_id: UserId) -> PasswordChangeTicketResponse:
        account = await self.get_account(conn, user_id)
        return PasswordChangeTicketResponse(ticket_url=await self.auth0.password_change_url(account.auth0_user_id))

    async def clear_mfa(self, conn: Connection, user_id: UserId) -> None:
        account = await self.get_account(conn, user_id)
        await self.auth0.remove_mfa_authenticators(account.auth0_user_id)

    async def resend_verification(self, conn: Connection, user_id: UserId) -> None:
        account = await self.get_account(conn, user_id)
        await self.auth0.send_verification_email(account.auth0_user_id)

    async def check_verification(self, conn: Connection, user_id: UserId) -> EmailVerificationResponse:
        """Ask Auth0 when FlowForm's record says unverified, and record a verified answer."""
        async with conn.transaction():
            account = await users.get_identity(conn, user_id)
            if account is None:
                return EmailVerificationResponse(email_verified=False)
            if account.email_verified:
                return EmailVerificationResponse(email_verified=True)
            identity = await self.auth0.get_email(account.auth0_user_id)
            verified = identity.verified and (identity.email or "").casefold() == account.email.casefold()
            if verified:
                await users.set_email_verified(conn, user_id, account.email)
            return EmailVerificationResponse(email_verified=verified)

    async def delete_account(self, conn: Connection, user_id: UserId) -> None:
        """Refused while the user owns a project, which would be left without an
        owner. The Auth0 identity is deleted before the commit."""
        async with conn.transaction():
            account = await self.get_account(conn, user_id)
            if await repository.owns_projects(conn, user_id):
                raise AccountOwnsProjectsError
            await repository.delete_user(conn, user_id)
            await self.auth0.delete_user(account.auth0_user_id)
