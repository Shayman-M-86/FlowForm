"""Account: the acting user's own account. Every route requires a user."""

from litestar import Request, Router, delete, get, patch, post
from litestar.datastructures import State
from litestar.di import NamedDependency
from litestar.params import JSONBody

from app.api.guards import require_user
from app.database.sessions import DbSession
from app.features.account.schemas import (
    ChangeEmailRequest,
    ChangeUsernameRequest,
    EmailVerificationRead,
    PasswordChangeTicket,
    ProfileRead,
    UpdateProfileRequest,
)
from app.features.account.service import AccountService
from app.models.schema.types import UserId


@get("/profile")
async def get_profile(
    request: Request[UserId, dict, State], core_session: DbSession, account_service: NamedDependency[AccountService]
) -> ProfileRead:
    return await account_service.get_profile(core_session, request.user)


@patch("/profile")
async def update_profile(
    data: JSONBody[UpdateProfileRequest],
    request: Request[UserId, dict, State],
    core_session: DbSession,
    account_service: NamedDependency[AccountService],
) -> ProfileRead:
    return await account_service.update_profile(core_session, request.user, data)


@post("/change-email", status_code=204)
async def change_email(
    data: JSONBody[ChangeEmailRequest],
    request: Request[UserId, dict, State],
    core_session: DbSession,
    account_service: NamedDependency[AccountService],
) -> None:
    """The new address must be verified again; Auth0 emails it a link."""
    await account_service.change_email(core_session, request.user, data)


@post("/change-username", status_code=204)
async def change_username(
    data: JSONBody[ChangeUsernameRequest],
    request: Request[UserId, dict, State],
    core_session: DbSession,
    account_service: NamedDependency[AccountService],
) -> None:
    await account_service.change_username(core_session, request.user, data)


@post("/change-password", status_code=200)
async def change_password(
    request: Request[UserId, dict, State], core_session: DbSession, account_service: NamedDependency[AccountService]
) -> PasswordChangeTicket:
    return await account_service.change_password(core_session, request.user)


@post("/clear-mfa", status_code=204)
async def clear_mfa(request: Request[UserId, dict, State], core_session: DbSession, account_service: NamedDependency[AccountService]) -> None:
    await account_service.clear_mfa(core_session, request.user)


@post("/resend-verification", status_code=204)
async def resend_verification(
    request: Request[UserId, dict, State], core_session: DbSession, account_service: NamedDependency[AccountService]
) -> None:
    await account_service.resend_verification(core_session, request.user)


@post("/check-verification", status_code=200)
async def check_verification(
    request: Request[UserId, dict, State], core_session: DbSession, account_service: NamedDependency[AccountService]
) -> EmailVerificationRead:
    return await account_service.check_verification(core_session, request.user)


@delete()
async def delete_account(request: Request[UserId, dict, State], core_session: DbSession, account_service: NamedDependency[AccountService]) -> None:
    """Refused while the user owns a project."""
    await account_service.delete_account(core_session, request.user)


router = Router(
    path="/account",
    route_handlers=[
        get_profile,
        update_profile,
        change_email,
        change_username,
        change_password,
        clear_mfa,
        resend_verification,
        check_verification,
        delete_account,
    ],
    guards=[require_user],
    tags=["Account"],
)
