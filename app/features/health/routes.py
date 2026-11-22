from litestar import Router, get
from litestar.di import NamedDependency
from litestar.params import SkipValidation
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.health.schemas import HealthStatus
from app.features.health.service import check_databases


@get("/live", sync_to_thread=False)
def liveness() -> HealthStatus:
    """Report whether the API process is running."""
    return HealthStatus(status="ok")


@get("/ready")
async def readiness(
    core_session: NamedDependency[SkipValidation[AsyncSession]],
    response_session: NamedDependency[SkipValidation[AsyncSession]],
) -> HealthStatus:
    """Check connectivity to both databases."""
    await check_databases(core_session, response_session)
    return HealthStatus(status="ready")


router = Router(
    "/health",
    route_handlers=[liveness, readiness],
    tags=["Health"],
    opt={"exclude_from_auth": True},
)
