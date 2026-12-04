"""Compose the routers owned by each API feature."""  # flowcheck: ignore[FF-C-005] the composition point: it imports one router per feature, so its imports grow with the features by design

from app.features.fake_encryption.routes import router as fake_encryption_router  # TODO(fake-encryption-demo)
from app.features.health.routes import router as health_router
from app.features.project_invitations.routes import router as project_invitation_router
from app.features.project_members.routes import router as project_member_router
from app.features.project_roles.routes import router as project_role_router
from app.features.projects.routes import router as project_router
from app.features.surveys.routes import router as survey_router
from app.features.users.routes import router as user_router

routers = [
    health_router,
    project_router,
    project_role_router,
    project_member_router,
    project_invitation_router,
    survey_router,
    user_router,
    fake_encryption_router,  # TODO(fake-encryption-demo): TEMPORARY AND FAKE
]
