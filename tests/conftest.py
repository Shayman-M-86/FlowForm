import os
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest
from auth0_api_python.errors import MissingAuthorizationError
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from litestar.testing import TestClient

from app.api.guards.permissions.tokens import Grant
from app.capabilities.encryption.keys import HybridPrivateKey
from app.capabilities.encryption.tokens import SubmissionIssuer, SubmissionVerifier, verification_keys
from app.core.app import create_app
from app.core.settings import Settings
from app.models.schema.enums import PermissionName
from app.models.schema.survey_document.validation.definitions import ValueDefinition
from app.models.schema.types import ProtocolVersion


@pytest.fixture(autouse=True)
def tracing_disabled_by_default(monkeypatch):
    """Tests run without exporting to a collector. Tracing tests opt back in."""
    monkeypatch.setenv("OTEL_SDK_DISABLED", "true")


@pytest.fixture
def health_settings():
    return {
        "auth0_issuer": "https://tenant.auth0.com/",
        "auth0_audience": "https://api.flowform.test",
        "permission_signing_secret": "test-only-permission-signing-key-32-bytes",
        "site_url": "https://app.flowform.test",
    }


@pytest.fixture(autouse=True)
def private_key_cache_directory(monkeypatch):
    """Each test gets its own tmpfs cache directory instead of the shared default."""
    with tempfile.TemporaryDirectory(dir="/dev/shm") as directory:
        os.chmod(directory, 0o700)
        monkeypatch.setenv("FLOWFORM_KEY_CACHE_DIRECTORY", directory)
        yield Path(directory)


@pytest.fixture
def mock_user_auth(monkeypatch):
    """Stub the Auth0 SDK boundary; retain the real identity middleware and guards.

    Existing authorization tests verify real signed tokens. These feature tests
    use a user UUID as the bearer value, or ``machine`` for a machine token.
    """

    async def verify_request(*, headers):
        authorization = headers["authorization"]
        if not authorization.startswith("Bearer "):
            raise MissingAuthorizationError()
        identity = authorization.removeprefix("Bearer ")
        if identity == "machine":
            return {"sub": "test-service@clients", "gty": "client-credentials"}
        return {"sub": "auth0|test", "https://flow-form.com.au/user_id": identity}

    monkeypatch.setattr(
        "app.api.middleware.authentication.create_auth0_client",
        lambda settings, client: SimpleNamespace(verify_request=verify_request),
    )


@pytest.fixture
def feature_client(mock_user_auth, health_settings):
    """A client for feature routes whose services are stubbed: the real
    application, middleware and guards on unused in-memory databases."""
    # _env_file is a pydantic-settings init option outside the field signature.
    values: dict = {
        **health_settings,
        "_env_file": None,
        "core_database_url": "sqlite+aiosqlite:///:memory:",
        "response_database_url": "sqlite+aiosqlite:///:memory:",
    }
    with TestClient(create_app(Settings(**values))) as client:
        yield client


@pytest.fixture
def granted(monkeypatch):
    """The permissions the guard's database lookup grants every user. Tests
    remove from the set to deny one."""
    permissions: set[PermissionName] = set()

    async def get_grant(session, user_id, project_id, survey_id):
        return Grant(user_id=user_id, project_id=project_id, survey_id=survey_id, permissions=frozenset(permissions))

    monkeypatch.setattr("app.api.guards.permissions.repository.get_grant", get_grant)
    return permissions


class Transaction:
    """Stands in for a session in service tests: records whether its
    transaction committed or rolled back."""

    def __init__(self) -> None:
        self.outcome: str | None = None

    def begin(self):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, error_type, error, traceback):
        self.outcome = "rolled back" if error else "committed"


@pytest.fixture
def transaction():
    return Transaction()


@pytest.fixture
def credential():
    key = Ed25519PrivateKey.generate()
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    issuer = SubmissionIssuer(pem, "test", "test:issuer", "test:snapshot", 3600)
    verifier = SubmissionVerifier(verification_keys({}, issuer), "test:issuer", "test:snapshot", 3600, frozenset({"response"}))
    recipient = HybridPrivateKey.generate()
    definitions = (
        ValueDefinition.model_validate(
            {"field_uuid": UUID(int=21), "answer_spec": {"type": "integer", "required": True, "constraints": {"min": 1, "max": 10}}}
        ),
    )
    token = issuer.issue(recipient.public_bytes(), b"L" * 32, "response", ProtocolVersion(1), definitions, int(time.time()))
    return SimpleNamespace(issuer=issuer, verifier=verifier, recipient=recipient, definitions=definitions, token=token)
