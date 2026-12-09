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

from app.api.errors import EXCEPTION_HANDLERS
from app.api.guards.machine import MachineClientGuard
from app.api.guards.permissions.before_send import attach_permission_token
from app.api.guards.permissions.guard import PermissionGuard
from app.api.middleware.authentication import Auth0AuthenticationMiddleware
from app.api.routers import routers
from app.capabilities.email.api import email_lifespan
from app.capabilities.email.service import EmailService
from app.capabilities.encryption.recovery import ResponseRecovery
from app.capabilities.encryption.survey_keys import SurveyKeys
from app.capabilities.encryption.tokens import MAX_CREDENTIAL_LIFETIME, SubmissionIssuer, SubmissionVerifier, verification_keys
from app.capabilities.fake_encryption.encryption import FakeEncryption
from app.capabilities.survey_access.tokens import SurveyAccess
from app.capabilities.survey_invitations.tokens import SurveyInvitations
from app.core.factory_functions import cors_config, http_lifespan, kms_lifespan, logging_config, openapi_config, provide_services
from app.core.settings import Settings
from app.database.config import database_configs
from app.features.account.service import AccountService
from app.features.account_invitations.service import AccountInvitationService
from app.features.fake_encryption.service import FakeEncryptionService
from app.features.project_invitations.service import InvitationService
from app.features.respondent_links.service import RespondentLinkService
from app.features.submission_results.service import ResultService
from app.features.submission_sessions.service import SessionService
from app.features.submission_snapshots.service import SnapshotService
from app.features.survey_links.service import SurveyLinkService
from app.integrations.auth0.management import create_auth0_management
from app.integrations.fake_kms import FakeKMSClient
from app.integrations.key_cache import key_cache_lifespan, provide_key_cache
from app.integrations.kms import KMS
from app.integrations.observability import configure_observability


def create_app(settings: Settings | None = None) -> Litestar:
    # ── 1. Settings ─────────────────────────────────────────────────────────────
    # BaseSettings reads required fields from the environment at runtime.
    settings = settings if settings is not None else Settings()

    # ── 2. Integrations ─────────────────────────────────────────────────────────
    # External systems and infrastructure clients. Uses: settings.
    http = httpx.AsyncClient(timeout=5, follow_redirects=False)
    core_db, response_db = database_configs(settings)
    telemetry_plugins, telemetry_lifespans = configure_observability(settings, [core_db.get_engine(), response_db.get_engine()])
    fake_kms = FakeKMSClient(key_id="fake-key-1")  # TODO(fake-encryption-demo): TEMPORARY AND FAKE
    auth0_management = create_auth0_management(settings, http)  # refuses every operation when unconfigured
    kms = KMS(settings.aws_region, settings.submission_encryption_kms_key is not None)

    # ── 3. Guards ───────────────────────────────────────────────────────────────
    # Shared instances the route guards delegate to through app state.
    permission_guard = PermissionGuard(settings.permission_signing_secret, core_db.create_session_maker())
    machine_client_guard = MachineClientGuard(settings.auth0_provisioning_client_id)

    # ── 4. Capabilities ─────────────────────────────────────────────────────────
    # Reusable application functionality. Uses: settings, integrations.
    fake_encryption = FakeEncryption(fake_kms)  # TODO(fake-encryption-demo): TEMPORARY AND FAKE
    email = EmailService(settings.email_from_address, settings.aws_region)  # SES opens in email_lifespan
    submission_issuer = SubmissionIssuer(
        settings.submission_signing_private_key.get_secret_value() if settings.submission_signing_private_key else None,
        settings.submission_signing_key_id,
        settings.submission_issuer,
        settings.submission_audience,
        settings.submission_lifetime_seconds,
    )
    submission_verifier = SubmissionVerifier(
        verification_keys(settings.submission_verification_keys, submission_issuer),
        settings.submission_issuer,
        settings.submission_audience,
        MAX_CREDENTIAL_LIFETIME,
        frozenset({settings.submission_store_namespace}),
    )
    survey_invitations = SurveyInvitations(settings.permission_signing_secret)
    survey_access = SurveyAccess(settings.permission_signing_secret)
    survey_keys = SurveyKeys(kms, settings.submission_environment, settings.submission_encryption_kms_key, settings.submission_linkage_kms_key)
    response_recovery = ResponseRecovery(survey_keys, settings.submission_store_namespace)

    # ── 5. Feature services ─────────────────────────────────────────────────────
    # One instance per FeatureService subclass.
    fake_encryption_service = FakeEncryptionService(fake_encryption)  # TODO(fake-encryption-demo): TEMPORARY AND FAKE
    invitation_service = InvitationService(email, str(settings.site_url))
    respondent_link_service = RespondentLinkService(survey_invitations, survey_access)
    survey_link_service = SurveyLinkService(email, survey_invitations, str(settings.site_url))
    account_service = AccountService(auth0_management)
    account_invitation_service = AccountInvitationService(auth0_management)
    submission_session_service = SessionService(survey_access, survey_keys, submission_issuer, response_recovery)
    snapshot_service = SnapshotService(submission_verifier)
    submission_result_service = ResultService(response_recovery)

    # ── Application ─────────────────────────────────────────────────────────────
    return Litestar(
        route_handlers=routers,
        exception_handlers=EXCEPTION_HANDLERS,
        before_send=[attach_permission_token],
        state=State({"permission_guard": permission_guard, "machine_client_guard": machine_client_guard}),
        dependencies={
            "key_cache": Provide(provide_key_cache, sync_to_thread=False),
            **provide_services(
                fake_encryption_service,  # TODO(fake-encryption-demo)
                invitation_service,
                survey_link_service,
                respondent_link_service,
                account_service,
                account_invitation_service,
                submission_session_service,
                snapshot_service,
                submission_result_service,
            ),
        },
        middleware=[DefineMiddleware(Auth0AuthenticationMiddleware, settings=settings, async_client=http)],
        plugins=[SQLAlchemyPlugin(config=[core_db, response_db]), *telemetry_plugins],
        lifespan=[
            partial(http_lifespan, http=http),
            partial(key_cache_lifespan, settings=settings),
            partial(email_lifespan, email=email),
            partial(kms_lifespan, kms=kms),
            *telemetry_lifespans,
        ],
        logging_config=logging_config(settings),
        cors_config=cors_config(settings),
        openapi_config=openapi_config(),
    )
