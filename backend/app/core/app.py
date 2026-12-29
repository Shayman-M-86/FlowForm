"""The composition root: every long-lived object is constructed here, once.

``create_app`` builds the application in five fixed stages, then assembles it.
Each stage may use only what earlier stages built, so the function reads top to
bottom in dependency order:

1. Settings          configuration read from the environment
2. Integrations      external systems and infrastructure clients
                     (HTTP, databases, telemetry, providers such as KMS)
3. Guards            shared authorization instances, stored in app state
4. Capabilities      reusable application functionality (app/capabilities/)
5. Feature services  service instances routes receive by injection

Something new goes in the stage matching its layer, never above what it
depends on. Construction does no network I/O: Auth0 discovery and JWKS are
fetched on first use, and the HTTP client connects lazily. Configuration worth
naming (logging, CORS, OpenAPI) and the HTTP client's lifecycle live in
``app.core.factory_functions``.
"""

from functools import partial

import httpx
from advanced_alchemy.extensions.litestar import SQLAlchemyPlugin
from litestar import Litestar
from litestar.datastructures import State
from litestar.di import Provide
from litestar.middleware import DefineMiddleware
from litestar.plugins.pydantic import PydanticPlugin
from openai import AsyncOpenAI

from app.api.errors import EXCEPTION_HANDLERS
from app.api.guards.machine import MachineClientGuard
from app.api.guards.permissions.before_send import attach_permission_token
from app.api.guards.permissions.guard import PermissionGuard
from app.api.middleware.authentication import Auth0AuthenticationMiddleware
from app.api.middleware.request_context import RequestContextMiddleware, attach_request_id
from app.api.openapi import RouteDocumentation
from app.api.routers import routers
from app.capabilities.email.api import email_lifespan
from app.capabilities.email.service import EmailService
from app.capabilities.encryption.recovery import ResponseRecovery
from app.capabilities.encryption.survey_keys import SurveyKeys
from app.capabilities.encryption.tokens import SubmissionIssuer, SubmissionVerifier, verification_keys
from app.capabilities.survey_access.tokens import SurveyAccess
from app.capabilities.survey_invitations.tokens import SurveyInvitations
from app.core.factory_functions import cors_config, http_lifespan, kms_lifespan, logging_config, openapi_config, provide_services
from app.core.settings import Settings
from app.database.config import database_configs
from app.database.native import NativeDatabase
from app.features.account.services.account import AccountService
from app.features.account.services.invitations import AccountInvitationService
from app.features.projects.services.invitations import InvitationService
from app.features.respondent.services.resolution import RespondentLinkService
from app.features.respondent.services.sessions import SessionService
from app.features.respondent.services.snapshots import SnapshotService
from app.features.submissions.service import ResultService
from app.features.surveys.services.ai_import import AIImportService
from app.features.surveys.services.links import SurveyLinkService
from app.features.surveys.services.versions import SurveyPublishService
from app.integrations.auth0.management import create_auth0_management
from app.integrations.key_cache import key_cache_lifespan, provide_key_cache
from app.integrations.kms import KMS
from app.integrations.observability import configure_observability


# flowcheck: ignore[FF-C-004] the composition root: constructing and wiring every service is its job
def create_app(settings: Settings | None = None) -> Litestar:
    # ── 1. Settings ─────────────────────────────────────────────────────────────
    # BaseSettings reads required fields from the environment at runtime.
    settings = settings if settings is not None else Settings()

    # ── 2. Integrations ─────────────────────────────────────────────────────────
    # External systems and infrastructure clients. Uses: settings.
    http = httpx.AsyncClient(timeout=5, follow_redirects=False)
    openai = (
        AsyncOpenAI(api_key=settings.flowform.openai.api_key.get_secret_value(), timeout=30, max_retries=1)
        if settings.flowform.openai.api_key
        else None
    )
    openai_lifespans = [openai] if openai is not None else []
    core_db, response_db = database_configs(settings)
    core_pg = NativeDatabase(settings.database.core)
    response_pg = NativeDatabase(settings.database.response)
    telemetry_plugins, telemetry_lifespans = configure_observability(settings, [core_db.get_engine(), response_db.get_engine()])
    auth0_management = create_auth0_management(settings, http)  # refuses every operation when unconfigured
    kms = KMS(settings.flowform.aws.region, settings.flowform.encryption.kms_key_arn is not None)

    # ── 3. Guards ───────────────────────────────────────────────────────────────
    # Shared instances the route guards delegate to through app state.
    permission_guard = PermissionGuard(settings.flowform.permission.signing_secret, core_pg.acquire)
    machine_client_guard = MachineClientGuard(settings.flowform.auth0.provisioning_client_id)

    # ── 4. Capabilities ─────────────────────────────────────────────────────────
    # Reusable application functionality. Uses: settings, integrations.
    email = EmailService(settings.flowform.email.from_address, settings.flowform.aws.region)  # SES opens in email_lifespan
    submission_issuer = SubmissionIssuer(
        settings.flowform.submission.signing_private_key.get_secret_value() if settings.flowform.submission.signing_private_key else None,
        settings.flowform.submission.signing_key_id,
        settings.flowform.submission.issuer,
        settings.flowform.submission.audience,
        settings.flowform.submission.lifetime_seconds,
    )
    submission_verifier = SubmissionVerifier(
        verification_keys(settings.flowform.submission.verification_keys, submission_issuer),
        settings.flowform.submission.issuer,
        settings.flowform.submission.audience,
        frozenset({settings.flowform.submission.store_namespace}),
    )
    survey_invitations = SurveyInvitations(settings.flowform.permission.signing_secret)
    survey_access = SurveyAccess(settings.flowform.permission.signing_secret)
    survey_keys = SurveyKeys(
        kms, settings.flowform.submission.environment, settings.flowform.encryption.kms_key_arn, settings.flowform.encryption.linkage_kms_key_arn
    )
    response_recovery = ResponseRecovery(survey_keys, settings.flowform.submission.store_namespace)

    # ── 5. Feature services ─────────────────────────────────────────────────────
    # One instance per FeatureService subclass.
    invitation_service = InvitationService(email, str(settings.flowform.server.site_url))
    respondent_link_service = RespondentLinkService(survey_invitations, survey_access)
    survey_publish_service = SurveyPublishService(survey_keys)
    survey_link_service = SurveyLinkService(email, survey_invitations, str(settings.flowform.server.site_url))
    account_service = AccountService(auth0_management)
    account_invitation_service = AccountInvitationService(auth0_management)
    submission_session_service = SessionService(survey_access, submission_issuer, response_recovery)
    snapshot_service = SnapshotService(submission_verifier, response_pg)
    submission_result_service = ResultService(response_recovery)
    ai_import_service = AIImportService(openai, settings.flowform.openai.model)

    # ── Application ─────────────────────────────────────────────────────────────
    return Litestar(
        route_handlers=routers,
        exception_handlers=EXCEPTION_HANDLERS,
        before_send=[attach_permission_token, attach_request_id],
        state=State({"permission_guard": permission_guard, "machine_client_guard": machine_client_guard}),
        dependencies={
            "core_conn": Provide(core_pg.provide),
            "response_conn": Provide(response_pg.provide),
            "key_cache": Provide(provide_key_cache, sync_to_thread=False),
            **provide_services(
                invitation_service,
                survey_publish_service,
                survey_link_service,
                respondent_link_service,
                account_service,
                account_invitation_service,
                submission_session_service,
                snapshot_service,
                submission_result_service,
                ai_import_service,
            ),
        },
        middleware=[
            DefineMiddleware(RequestContextMiddleware),
            DefineMiddleware(Auth0AuthenticationMiddleware, settings=settings, async_client=http),
        ],
        plugins=[
            SQLAlchemyPlugin(config=[core_db, response_db]),
            PydanticPlugin(prefer_alias=True),
            RouteDocumentation(),
            *telemetry_plugins,
        ],
        lifespan=[
            core_pg.lifespan,
            response_pg.lifespan,
            partial(http_lifespan, http=http),
            partial(key_cache_lifespan, settings=settings),
            partial(email_lifespan, email=email),
            partial(kms_lifespan, kms=kms),
            *openai_lifespans,
            *telemetry_lifespans,
        ],
        logging_config=logging_config(settings),
        cors_config=cors_config(settings),
        openapi_config=openapi_config(),
    )
