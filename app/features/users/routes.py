"""User routes. Provisioning is called only by the Auth0 Post-Login Action
(docs/architecture/authentication.md), never by the frontend."""

from litestar import Router, post
from litestar.di import NamedDependency
from litestar.params import JSONBody, SkipValidation
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.guards.service import require_service_scope
from app.features.users import service
from app.features.users.schemas import ProvisionedUser, ProvisionUserRequest

PROVISION_SCOPE = "users:provision"


@post("/provision", status_code=200, opt={"scope": PROVISION_SCOPE}, include_in_schema=False)
async def provision_user(
    data: JSONBody[ProvisionUserRequest],
    core_session: NamedDependency[SkipValidation[AsyncSession]],
) -> ProvisionedUser:
    """Return the FlowForm user for an Auth0 user, creating it on first sign-in. Idempotent."""
    return await service.provision_user(core_session, data)


router = Router(
    path="/users",
    route_handlers=[provision_user],
    guards=[require_service_scope],
    tags=["Users"],
)
