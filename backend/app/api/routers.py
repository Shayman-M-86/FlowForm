"""Compose the routers owned by each API feature."""  # flowcheck: ignore[FF-C-005] the composition point: it imports one router per feature, so its imports grow with the features by design

from litestar import Router

from app.features.account.routes.account import router as account_router
from app.features.account.routes.account import user_router
from app.features.account.routes.invitations import invitation_router as account_invitation_router
from app.features.account.routes.invitations import public_invitation_router as account_invitation_public_router
from app.features.health.routes import router as health_router
from app.features.projects.routes.projects import role_router as project_role_router
from app.features.projects.routes.projects import router as project_router
from app.features.projects.routes.surveys import survey_member_router, survey_role_router
from app.features.projects.routes.team import invitation_router as project_invitation_router
from app.features.projects.routes.team import member_router as project_member_router
from app.features.respondent.routes import catalogue_router as public_survey_router
from app.features.respondent.routes import resolution_router as respondent_link_router
from app.features.respondent.routes import session_router as submission_session_router
from app.features.respondent.routes import snapshot_router as submission_snapshot_router
from app.features.subjects.routes import participant_router
from app.features.subjects.routes import router as subject_router
from app.features.submissions.routes import router as submission_result_router
from app.features.surveys.routes.links import router as survey_link_router
from app.features.surveys.routes.surveys import ai_import_router
from app.features.surveys.routes.surveys import router as survey_router
from app.features.surveys.routes.versions import router as survey_version_router

routers = [
    Router(
        path="/api/v1",
        route_handlers=[
            health_router,
            ai_import_router,
            public_survey_router,
            project_router,
            project_role_router,
            project_member_router,
            project_invitation_router,
            account_router,
            account_invitation_router,
            account_invitation_public_router,
            participant_router,
            subject_router,
            survey_router,
            survey_version_router,
            survey_role_router,
            survey_member_router,
            survey_link_router,
            respondent_link_router,
            submission_session_router,
            submission_snapshot_router,
            submission_result_router,
            user_router,
        ],
    )
]
