import sqlite3
from contextlib import closing
from typing import Any

from litestar import get
from litestar.di import NamedDependency
from litestar.params import SkipValidation
from litestar.testing import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.app import create_app
from app.core.settings import Settings


def test_liveness_and_readiness(tmp_path, health_settings):
    core_db = tmp_path / "core.db"
    response_db = tmp_path / "response.db"
    # Raw env-style inputs: pydantic coerces them, which type checkers cannot see.
    values: dict[str, Any] = {
        **health_settings,
        "core_database_url": f"sqlite+aiosqlite:///{core_db}",
        "response_database_url": f"sqlite+aiosqlite:///{response_db}",
    }
    settings = Settings(**values)
    with TestClient(create_app(settings)) as client:
        assert client.get("/health/live").json() == {"status": "ok"}
        assert not core_db.exists()
        assert not response_db.exists()

        assert client.get("/health/ready").json() == {"status": "ready"}
        assert core_db.is_file()
        assert response_db.is_file()

        paths = client.get("/schema/openapi.json").json()["paths"]
        assert "/health/live" in paths
        assert "/health/ready" in paths
        assert "parameters" not in paths["/health/ready"]["get"]
        assert paths["/health/live"]["get"]["tags"] == ["Health"]
        assert paths["/health/ready"]["get"]["tags"] == ["Health"]
        survey = paths["/projects/{project_id}/surveys/{survey_id}"]["get"]
        assert survey["tags"] == ["Surveys"]


def test_readiness_failure_preserves_liveness(tmp_path, health_settings):
    missing_db = tmp_path / "missing" / "response.db"
    # Raw env-style inputs: pydantic coerces them, which type checkers cannot see.
    values: dict[str, Any] = {
        **health_settings,
        "core_database_url": "sqlite+aiosqlite:///:memory:",
        "response_database_url": f"sqlite+aiosqlite:///{missing_db}",
    }
    settings = Settings(**values)
    with TestClient(create_app(settings)) as client:
        response = client.get("/health/ready")

        assert response.status_code == 503
        assert response.headers["content-type"] == "application/problem+json"
        assert response.json() == {
            "status": 503,
            "title": "Service Unavailable",
            "detail": "A required database is unavailable.",
        }
        assert client.get("/health/live").status_code == 200


def test_request_sessions_are_distinct_and_require_explicit_commit(
    tmp_path, health_settings
):
    core_db = tmp_path / "core.db"
    response_db = tmp_path / "response.db"
    for database in (core_db, response_db):
        with closing(sqlite3.connect(database, autocommit=True)) as connection:
            connection.execute("CREATE TABLE probe (value TEXT NOT NULL)")

    @get("/transaction-probe", opt={"exclude_from_auth": True})
    async def transaction_probe(
        core_session: NamedDependency[SkipValidation[AsyncSession]],
        response_session: NamedDependency[SkipValidation[AsyncSession]],
    ) -> None:
        assert core_session is not response_session
        async with core_session.begin():
            await core_session.execute(text("INSERT INTO probe VALUES ('core')"))
        await response_session.execute(text("INSERT INTO probe VALUES ('response')"))

    # Raw env-style inputs: pydantic coerces them, which type checkers cannot see.
    values: dict[str, Any] = {
        **health_settings,
        "core_database_url": f"sqlite+aiosqlite:///{core_db}",
        "response_database_url": f"sqlite+aiosqlite:///{response_db}",
    }
    app = create_app(Settings(**values))
    app.register(transaction_probe)
    with TestClient(app) as client:
        assert client.get("/transaction-probe").status_code == 200

    with closing(sqlite3.connect(core_db, autocommit=True)) as connection:
        assert connection.execute("SELECT value FROM probe").fetchall() == [("core",)]
    with closing(sqlite3.connect(response_db, autocommit=True)) as connection:
        assert connection.execute("SELECT value FROM probe").fetchall() == []
