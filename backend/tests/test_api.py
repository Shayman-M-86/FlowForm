import asyncio
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

from litestar.testing import TestClient

from app.core.app import create_app
from app.database.native import NativeDatabase
from app.features.health.service import ReadinessService
from tests.settings_values import make_settings


def test_liveness_and_readiness(monkeypatch):
    query = AsyncMock()
    now = 100
    monkeypatch.setattr("app.features.health.service.monotonic", lambda: now)

    @asynccontextmanager
    async def acquire(self, *, stateless):
        assert stateless
        yield query

    monkeypatch.setattr(NativeDatabase, "acquire", acquire)
    with TestClient(create_app(make_settings())) as client:
        assert client.get("/api/v1/health/live").json() == {"status": "ok"}
        query.fetchval.assert_not_awaited()
        assert client.get("/api/v1/health/ready").json() == {"status": "ready"}
        assert client.get("/api/v1/health/ready").status_code == 200
        assert query.fetchval.await_count == 2
        now += 5
        query.fetchval.side_effect = OSError
        assert client.get("/api/v1/health/ready").status_code == 503
        assert client.get("/api/v1/health/ready").json()["detail"] == "A required database is unavailable."
        assert query.fetchval.await_count == 3
        assert client.get("/api/v1/health/live").status_code == 200
        now += 5
        query.fetchval.side_effect = None
        assert client.get("/api/v1/health/ready").status_code == 200
        assert query.fetchval.await_count == 5
        paths = client.get("/schema/openapi.json").json()["paths"]
        assert all(path.startswith("/api/v1/") for path in paths)
        assert "parameters" not in paths["/api/v1/health/ready"]["get"]
        assert paths["/api/v1/projects/{project_id}/surveys/{survey_id}"]["get"]["tags"] == ["Surveys"]


def test_concurrent_probes_share_one_check(monkeypatch):
    query = AsyncMock()

    @asynccontextmanager
    async def acquire(self, *, stateless):
        await asyncio.sleep(0)
        yield query

    monkeypatch.setattr(NativeDatabase, "acquire", acquire)
    db = make_settings().database
    service = ReadinessService(NativeDatabase(db.core), NativeDatabase(db.response))

    async def run():
        await asyncio.gather(*(service.check() for _ in range(12)))

    asyncio.run(run())
    assert query.fetchval.await_count == 2
