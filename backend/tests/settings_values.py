"""Application settings for tests: the required values, in-memory databases, and
per-group overrides, without reading a .env file."""

from typing import Any

from app.core.settings import Settings

MEMORY = "sqlite+aiosqlite:///:memory:"


def settings_values(core: str = MEMORY, response: str = MEMORY, **groups: dict[str, Any]) -> dict[str, Any]:
    """``Settings`` input. Each keyword names a FLOWFORM group whose fields it overrides."""
    flowform: dict[str, dict[str, Any]] = {
        "auth0": {"domain": "tenant.auth0.com", "audience": "https://api.flowform.test"},
        "permission": {"signing_secret": "test-only-permission-signing-key-32-bytes"},
        "server": {"site_url": "https://app.flowform.test"},
    }
    for group, fields in groups.items():
        flowform[group] = {**flowform.get(group, {}), **fields}
    return {"_env_file": None, "flowform": flowform, "database": {"core": {"url": core}, "response": {"url": response}}}


def make_settings(core: str = MEMORY, response: str = MEMORY, **groups: dict[str, Any]) -> Settings:
    return Settings(**settings_values(core, response, **groups))
