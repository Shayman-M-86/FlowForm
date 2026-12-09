"""Compose the routers owned by each API feature."""  # flowcheck: ignore[FF-C-005] the composition point: it imports one router per feature, so its imports grow with the features by design

from app.features.account.routes import router as account_router
from app.features.account_invitations.routes import public_router as account_invitation_public_router
from app.features.account_invitations.routes import router as account_invitation_router
from app.features.ai_import.routes import router as ai_import_router
from app.features.health.routes import router as health_router
from app.features.participants.routes import router as participant_router
from app.features.project_invitations.routes import router as project_invitation_router
from app.features.project_members.routes import router as project_member_router
from app.features.project_roles.routes import router as project_role_router
from app.features.projects.routes import router as project_router
from app.features.public_surveys.routes import router as public_survey_router
from app.features.respondent_links.routes import router as respondent_link_router
from app.features.subjects.routes import router as subject_router
from app.features.submission_results.routes import router as submission_result_router
from app.features.submission_sessions.routes import router as submission_session_router
from app.features.submission_snapshots.routes import router as submission_snapshot_router
from app.features.survey_links.routes import router as survey_link_router
from app.features.survey_members.routes import router as survey_member_router
from app.features.survey_publishing.routes import router as survey_publishing_router
from app.features.survey_roles.routes import router as survey_role_router
from app.features.survey_versions.routes import router as survey_version_router
from app.features.surveys.routes import router as survey_router
from app.features.users.routes import router as user_router

routers = [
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
    survey_publishing_router,
    survey_role_router,
    survey_member_router,
    survey_link_router,
    respondent_link_router,
    submission_session_router,
    submission_snapshot_router,
    submission_result_router,
    user_router,
]
