from litestar import Router, get

from app.database.sessions import DbSession
from app.features.health.schemas import HealthStatusResponse
from app.features.health.service import check_databases

ROUTE = "/health"


@get(ROUTE + "/live", sync_to_thread=False)
def liveness() -> HealthStatusResponse:
    """Report whether the API process is running."""
    return HealthStatusResponse(status="ok")


@get(ROUTE + "/ready")
async def readiness(
    core_session: DbSession,
    response_session: DbSession,
) -> HealthStatusResponse:
    """Check connectivity to both databases."""
    await check_databases(core_session, response_session)
    return HealthStatusResponse(status="ready")


router = Router(
    path="",
    route_handlers=[liveness, readiness],
    tags=["Health"],
    opt={"exclude_from_auth": True},
)
