import pytest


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
