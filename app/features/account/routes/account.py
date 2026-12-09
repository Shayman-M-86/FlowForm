"""Account: the acting user's own account, where every route requires a user;
and user provisioning, called only by the Auth0 Post-Login Action
(docs/architecture/authentication.md), never by the frontend."""

from litestar import Request, Router, delete, get, patch, post
from litestar.datastructures import State
from litestar.di import NamedDependency
from litestar.params import JSONBody

from app.api.guards import require_machine_scope, require_user
from app.database.sessions import DbSession
from app.features.account.schemas import (
    ChangeEmailRequest,
    ChangeUsernameRequest,
    EmailVerificationRead,
    PasswordChangeTicket,
    ProfileRead,
    ProvisionedUser,
    ProvisionUserRequest,
    UpdateProfileRequest,
)
from app.features.account.services import account as service
from app.features.account.services.account import AccountService
from app.models.schema.types import UserId

PROVISION_SCOPE = "users:provision"


ROUTE = "/account"


@get(ROUTE + "/profile")
async def get_profile(
    request: Request[UserId, dict, State], core_session: DbSession, account_service: NamedDependency[AccountService]
) -> ProfileRead:
    return await account_service.get_profile(core_session, request.user)


@patch(ROUTE + "/profile")
async def update_profile(
    data: JSONBody[UpdateProfileRequest],
    request: Request[UserId, dict, State],
    core_session: DbSession,
    account_service: NamedDependency[AccountService],
) -> ProfileRead:
    return await account_service.update_profile(core_session, request.user, data)


@post(ROUTE + "/change-email", status_code=204)
async def change_email(
    data: JSONBody[ChangeEmailRequest],
    request: Request[UserId, dict, State],
    core_session: DbSession,
    account_service: NamedDependency[AccountService],
) -> None:
    """The new address must be verified again; Auth0 emails it a link."""
    await account_service.change_email(core_session, request.user, data)


@post(ROUTE + "/change-username", status_code=204)
async def change_username(
    data: JSONBody[ChangeUsernameRequest],
    request: Request[UserId, dict, State],
    core_session: DbSession,
    account_service: NamedDependency[AccountService],
) -> None:
    await account_service.change_username(core_session, request.user, data)


@post(ROUTE + "/change-password", status_code=200)
async def change_password(
    request: Request[UserId, dict, State], core_session: DbSession, account_service: NamedDependency[AccountService]
) -> PasswordChangeTicket:
    return await account_service.change_password(core_session, request.user)


@post(ROUTE + "/clear-mfa", status_code=204)
async def clear_mfa(request: Request[UserId, dict, State], core_session: DbSession, account_service: NamedDependency[AccountService]) -> None:
    await account_service.clear_mfa(core_session, request.user)


@post(ROUTE + "/resend-verification", status_code=204)
async def resend_verification(
    request: Request[UserId, dict, State], core_session: DbSession, account_service: NamedDependency[AccountService]
) -> None:
    await account_service.resend_verification(core_session, request.user)


@post(ROUTE + "/check-verification", status_code=200)
async def check_verification(
    request: Request[UserId, dict, State], core_session: DbSession, account_service: NamedDependency[AccountService]
) -> EmailVerificationRead:
    return await account_service.check_verification(core_session, request.user)


@delete(ROUTE)
async def delete_account(request: Request[UserId, dict, State], core_session: DbSession, account_service: NamedDependency[AccountService]) -> None:
    """Refused while the user owns a project."""
    await account_service.delete_account(core_session, request.user)


router = Router(
    path="",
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


@post("/users/provision", status_code=200, opt={"scope": PROVISION_SCOPE}, include_in_schema=False)
async def provision_user(
    data: JSONBody[ProvisionUserRequest],
    core_session: DbSession,
) -> ProvisionedUser:
    """Return the FlowForm user for an Auth0 user, creating it on first sign-in. Idempotent."""
    return await service.provision_user(core_session, data)


user_router = Router(
    path="",
    route_handlers=[provision_user],
    guards=[require_machine_scope],
    tags=["Users"],
)
