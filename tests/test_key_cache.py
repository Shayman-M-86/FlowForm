import multiprocessing
import os
from typing import Any

import pytest
from flowform_cache import SharedKeyCache
from litestar import Litestar, get, put
from litestar.di import NamedDependency
from litestar.params import FromPath, JSONBody, SkipValidation
from litestar.testing import TestClient

from app.core.app import create_app
from app.core.settings import Settings

KeyCache = NamedDependency[SkipValidation[SharedKeyCache]]


@get(
    "/test/keys/{identifier:str}", opt={"exclude_from_auth": True}, sync_to_thread=False
)
def read_key(
    key_cache: KeyCache, identifier: FromPath[str]
) -> dict[str, str | int | None]:
    key = key_cache.get(identifier)
    return {"key": key.hex() if key else None, "pid": os.getpid()}


@put(
    "/test/keys/{identifier:str}", opt={"exclude_from_auth": True}, sync_to_thread=False
)
def write_key(
    key_cache: KeyCache, identifier: FromPath[str], data: JSONBody[dict[str, str]]
) -> bool:
    return key_cache.set(identifier, bytes.fromhex(data["key"]), ttl=60)


def build_app(base_settings: dict, **overrides) -> Litestar:
    # Raw env-style inputs: pydantic coerces them, which type checkers cannot see.
    values: dict[str, Any] = {
        **base_settings,
        "core_database_url": "sqlite+aiosqlite:///:memory:",
        "response_database_url": "sqlite+aiosqlite:///:memory:",
        **overrides,
    }
    settings = Settings(**values)
    app = create_app(settings)
    app.register(read_key)
    app.register(write_key)
    return app


def worker(base_settings: dict, number: int, results) -> None:
    """One API worker process: its own app, lifespan and cache handle."""
    with TestClient(build_app(base_settings)) as client:
        shared = client.get("/test/keys/shared").json()
        stored = client.put(
            f"/test/keys/worker-{number}", json={"key": f"{number:02x}" * 32}
        ).json()
        results.put((number, shared["pid"], shared["key"], stored))


def test_workers_share_keys_through_the_app(health_settings):
    # Spawn, like uvicorn --workers: each child imports and builds the app anew.
    context = multiprocessing.get_context("spawn")
    with TestClient(build_app(health_settings)) as client:
        assert client.get("/test/keys/shared").json()["key"] is None
        assert client.put("/test/keys/shared", json={"key": "ab" * 32}).json()

        results = context.Queue()
        processes = [
            context.Process(target=worker, args=(health_settings, number, results))
            for number in range(1, 4)
        ]
        for process in processes:
            process.start()
        outcomes = sorted(results.get(timeout=60) for _ in processes)
        for process in processes:
            process.join(timeout=10)
            assert process.exitcode == 0

        # Every worker saw the parent's key, from its own process.
        pids = {pid for _, pid, _, _ in outcomes}
        assert len(pids) == 3 and os.getpid() not in pids
        assert [key for _, _, key, _ in outcomes] == ["ab" * 32] * 3
        assert [stored for *_, stored in outcomes] == [True] * 3

        # And the parent sees every worker's key after those processes exited.
        for number in range(1, 4):
            response = client.get(f"/test/keys/worker-{number}").json()
            assert response["key"] == f"{number:02x}" * 32


def test_mismatched_capacity_stops_startup(health_settings):
    with TestClient(build_app(health_settings, key_cache_capacity=100)):
        mismatched = build_app(health_settings, key_cache_capacity=200)
        # Litestar wraps startup failures in an exception group.
        with pytest.raises(BaseExceptionGroup) as failure:
            with TestClient(mismatched):
                pass
        assert failure.group_contains(ValueError, match="capacity mismatch")
