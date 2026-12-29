import time
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any, cast
from uuid import uuid4

import pytest
from asyncpg import Connection
from auth0_api_python.errors import MissingAuthorizationError
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from flowform_cache import SurveyPublicKeyCache
from litestar.testing import TestClient
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.guards.permissions.tokens import Grant
from app.capabilities.encryption.claims import encode_definitions
from app.capabilities.encryption.keys import HybridPrivateKey
from app.capabilities.encryption.tokens import SubmissionIssuer, SubmissionVerifier, verification_keys
from app.core.app import create_app
from app.database.native import NativeDatabase
from app.models.schema.enums import PermissionName
from app.models.schema.survey_document.definitions import IntegerDefinition
from app.models.schema.survey_document.types import SurveyFieldKey
from app.models.schema.types import ProtocolVersion
from tests.settings_values import make_settings


@pytest.fixture(autouse=True)
def tracing_disabled_by_default(monkeypatch):
    """Tests run without exporting to a collector. Tracing tests opt back in."""
    monkeypatch.setenv("OTEL_SDK_DISABLED", "true")


@pytest.fixture(autouse=True)
def key_cache_namespace(monkeypatch):
    """Each test gets a private shared-memory name, inherited by spawned workers."""
    name = f"api-test-{uuid4().hex}"
    monkeypatch.setenv("FLOWFORM_CACHE_NAME", name)
    yield name
    SurveyPublicKeyCache(name).unlink()


@pytest.fixture
def survey_key_cache():
    cache = SurveyPublicKeyCache(f"keys-test-{uuid4().hex}", 16)
    yield cache
    cache.unlink()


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
def stub_native_connections(monkeypatch):
    @asynccontextmanager
    async def acquire(self, *, stateless=False):
        yield Transaction()

    monkeypatch.setattr(NativeDatabase, "acquire", acquire)


@pytest.fixture
def feature_client(mock_user_auth, stub_native_connections):
    """A client for feature routes whose services are stubbed: the real
    application, middleware and guards on unused in-memory databases."""
    with TestClient(create_app(make_settings())) as client:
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

    def transaction(self, *, isolation: str | None = None):
        return self

    def begin(self):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, error_type, error, traceback):
        self.outcome = "rolled back" if error else "committed"


def connection(fake: Any) -> Connection:
    return cast(Connection, fake)


def session(fake: Any) -> AsyncSession:
    """A fake session (``Transaction`` or ``None``) typed as the session services take."""
    return cast(AsyncSession, fake)


def integrity_error(driver: type[Exception], constraint: str) -> IntegrityError:
    """What SQLAlchemy raises when the database refuses a write on ``constraint``."""
    cause = driver("database refused")
    setattr(cause, "constraint_name", constraint)
    original = Exception()
    original.__cause__ = cause
    return IntegrityError("write", {}, original)


@pytest.fixture
def transaction():
    return Transaction()


@pytest.fixture
def credential():
    key = Ed25519PrivateKey.generate()
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    issuer = SubmissionIssuer(pem, "test", "test:issuer", "test:snapshot", 3600)
    verifier = SubmissionVerifier(verification_keys({}, issuer), "test:issuer", "test:snapshot", frozenset({"response"}))
    recipient = HybridPrivateKey.generate()
    definitions = (IntegerDefinition(field_key=SurveyFieldKey(21), min=1, max=10),)
    claim = encode_definitions(definitions)
    token = issuer.issue(recipient.public_bytes(), b"L" * 32, "response", ProtocolVersion(1), claim, int(time.time()))
    return SimpleNamespace(issuer=issuer, verifier=verifier, recipient=recipient, definitions=definitions, claim=claim, token=token)
