import pytest


@pytest.fixture
def health_settings():
    return {
        "app_mode": "health",
        "auth0_issuer": "https://tenant.auth0.com/",
        "auth0_audience": "https://api.flowform.test",
        "permission_signing_secret": "test-only-permission-signing-key-32-bytes",
    }
