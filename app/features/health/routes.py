from litestar import Router, get

from app.database.sessions import DbSession
from app.features.health.schemas import HealthStatus
from app.features.health.service import check_databases

ROUTE = "/health"


@get(ROUTE + "/live", sync_to_thread=False)
def liveness() -> HealthStatus:
    """Report whether the API process is running."""
    return HealthStatus(status="ok")


@get(ROUTE + "/ready")
async def readiness(
    core_session: DbSession,
    response_session: DbSession,
) -> HealthStatus:
    """Check connectivity to both databases."""
    await check_databases(core_session, response_session)
    return HealthStatus(status="ready")


router = Router(
    path="",
    route_handlers=[liveness, readiness],
    tags=["Health"],
    opt={"exclude_from_auth": True},
)
