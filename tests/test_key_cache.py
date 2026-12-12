import multiprocessing
import os
from hashlib import sha256
from typing import Any

import msgspec
import pytest
from flowform_cache import public_keys_digest
from litestar import Litestar, get, put
from litestar.params import FromPath, JSONBody
from litestar.testing import TestClient

from app.core.app import create_app
from app.integrations.key_cache import KeyCacheHandle
from tests.settings_values import make_settings


@get("/test/keys/{survey_id:int}", opt={"exclude_from_auth": True}, sync_to_thread=False)
def read_key(key_cache: KeyCacheHandle, survey_id: FromPath[int]) -> dict[str, str | int | None]:
    keys = key_cache.get(survey_id, 1)
    return {"encryption": keys[1].hex() if keys else None, "linkage": keys[2].hex() if keys else None, "pid": os.getpid()}


@put("/test/keys/{survey_id:int}", opt={"exclude_from_auth": True}, sync_to_thread=False)
def write_key(key_cache: KeyCacheHandle, survey_id: FromPath[int], data: JSONBody[dict[str, str]]) -> str:
    return key_cache.insert(survey_id, 1, 1, bytes.fromhex(data["encryption"]), bytes.fromhex(data["linkage"])).hex()


def build_app(**cache: Any) -> Litestar:
    app = create_app(make_settings(cache=cache))
    app.register(read_key)
    app.register(write_key)
    return app


def worker(number: int, results) -> None:
    with TestClient(build_app()) as client:
        shared = client.get("/test/keys/42").json()
        value = f"{number:02x}" * 1216
        stored = client.put(f"/test/keys/{100 + number}", json={"encryption": value, "linkage": value})
        results.put((shared["pid"], shared["encryption"], shared["linkage"], stored.status_code))


def test_spawned_api_workers_share_both_public_keys():
    context = multiprocessing.get_context("spawn")
    with TestClient(build_app()) as client:
        assert client.get("/test/keys/42").json()["encryption"] is None
        assert client.put("/test/keys/42", json={"encryption": "ab" * 1216, "linkage": "cd" * 1216}).status_code == 200
        results = context.Queue()
        processes = [context.Process(target=worker, args=(number, results)) for number in range(1, 4)]
        try:
            for process in processes:
                process.start()
            outcomes = [results.get(timeout=30) for _ in processes]
            for process in processes:
                process.join(timeout=10)
                assert process.exitcode == 0
            assert len({pid for pid, *_ in outcomes}) == 3
            assert all(
                pid != os.getpid() and encryption == "ab" * 1216 and linkage == "cd" * 1216 and status == 200
                for pid, encryption, linkage, status in outcomes
            )
            for number in range(1, 4):
                response = client.get(f"/test/keys/{100 + number}").json()
                assert response["encryption"] == response["linkage"] == f"{number:02x}" * 1216
        finally:
            for process in processes:
                if process.is_alive():
                    process.kill()
                    process.join(timeout=5)
            results.close()


def test_mismatched_capacity_stops_startup():
    with TestClient(build_app()):
        with pytest.raises(BaseExceptionGroup) as failure, TestClient(build_app(capacity=200)):
            pass
        assert failure.group_contains(ValueError, match="capacity mismatch")


@pytest.mark.parametrize("survey_id", [1, 127, 128, 255, 256, 65535, 65536, 2**32 - 1, 2**32, 2**63 - 1])
@pytest.mark.parametrize("version", [1, 127, 128, 255, 256, 32767])
def test_rust_fingerprint_preserves_the_signed_token_format(survey_id, version):
    encryption, linkage = b"e" * 1216, b"l" * 1216
    encoded = msgspec.msgpack.encode([survey_id, version, 1, encryption, linkage])
    assert public_keys_digest(survey_id, version, 1, encryption, linkage) == sha256(encoded).digest()
