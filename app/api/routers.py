"""Compose the routers owned by each API feature."""

from app.features.health.routes import router as health_router
from app.features.project_roles.routes import router as project_role_router
from app.features.projects.routes import router as project_router
from app.features.surveys.routes import router as survey_router
from app.features.users.routes import router as user_router

routers = [health_router, project_router, project_role_router, survey_router, user_router]
