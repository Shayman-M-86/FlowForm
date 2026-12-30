from litestar import Router, get

from app.api.services import Service
from app.features.health.schemas import HealthStatusResponse
from app.features.health.service import ReadinessService

ROUTE = "/health"


@get(ROUTE + "/live", sync_to_thread=False)
def liveness() -> HealthStatusResponse:
    """Report whether the API process is running."""
    return HealthStatusResponse(status="ok")


@get(ROUTE + "/ready")
async def readiness(readiness_service: Service[ReadinessService]) -> HealthStatusResponse:
    """Check connectivity to both databases."""
    await readiness_service.check()
    return HealthStatusResponse(status="ready")


router = Router(
    path="",
    route_handlers=[liveness, readiness],
    tags=["Health"],
    opt={"exclude_from_auth": True},
)
