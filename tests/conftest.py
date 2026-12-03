import os
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from auth0_api_python.errors import MissingAuthorizationError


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
