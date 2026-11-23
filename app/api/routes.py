"""Route composition: which routes exist and which guards protect them."""

from litestar import Router

from app.api.guards.permissions.guard import PermissionGuard
from app.features.health.routes import router as health_router
from app.features.surveys.routes import routes as survey_routes


def build_routes(permission_guard: PermissionGuard) -> list[Router]:
    return [
        health_router,
        Router(
            "/projects/{project_id:int}/surveys",
            route_handlers=survey_routes,
            guards=[permission_guard],
            tags=["Surveys"],
        ),
    ]
