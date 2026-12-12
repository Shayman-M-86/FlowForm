import concurrent.futures
import json
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import pytest
from flowform_cache import SurveyPublicKeyCache, public_keys_digest

WORKER = Path(__file__).with_name("worker.py")
ENCRYPTION = b"a" * 1216
LINKAGE = b"b" * 1216


@pytest.fixture
def caches():
    handles = []

    def create(capacity=128):
        cache = SurveyPublicKeyCache(f"cache-test-{uuid4().hex}", capacity)
        handles.append(cache)
        return cache

    yield create
    for cache in handles:
        cache.unlink()


def worker(mode, name, **options):
    return subprocess.Popen(
        [sys.executable, str(WORKER), mode, name, json.dumps(options)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def collect(process):
    try:
        stdout, stderr = process.communicate(timeout=15)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate(timeout=3)
        pytest.fail("cache worker exceeded its external watchdog")
    assert process.returncode == 0, stderr
    return json.loads(stdout)


def test_survey_version_collision_delete_and_isolation(caches):
    cache, other = caches(1), caches(1)
    assert cache.get(42, 1) is None
    digest = cache.insert(42, 1, 1, ENCRYPTION, LINKAGE)
    assert digest == public_keys_digest(42, 1, 1, ENCRYPTION, LINKAGE)
    assert cache.get(42, 1, expected_digest=digest) == (1, ENCRYPTION, LINKAGE)
    assert other.get(42, 1) is None
    cache.insert(42, 2, 1, LINKAGE, ENCRYPTION)
    assert cache.get(42, 1) is None
    assert not cache.delete(42, 1)
    assert cache.get(42, 2) == (1, LINKAGE, ENCRYPTION)
    cache.insert(43, 2, 1, ENCRYPTION, LINKAGE)
    assert cache.get(42, 2) is None
    assert cache.delete(43, 2)
    assert cache.get(43, 2) is None
    assert cache.capacity == 1 and "aaaa" not in repr(cache)


def test_digest_substitution_is_a_miss(caches):
    cache = caches()
    signed = cache.insert(42, 1, 1, ENCRYPTION, LINKAGE)
    cache.insert(42, 1, 1, LINKAGE, ENCRYPTION)
    assert cache.get(42, 1, expected_digest=signed) is None


def test_expiry_independent_workers_and_reuse(caches):
    cache = caches()
    cache.insert(42, 1, 1, ENCRYPTION, LINKAGE)
    assert collect(worker("read", cache.name))["ok"]
    cache.insert(42, 1, 1, ENCRYPTION, LINKAGE, ttl=0.02)
    time.sleep(0.04)
    assert cache.get(42, 1) is None
    assert not cache.delete(42, 1)  # lazy expiry already reclaimed this slot
    cache.insert(42, 1, 1, ENCRYPTION, LINKAGE)
    assert cache.get(42, 1) is not None


def test_eight_workers_initialize_the_same_segment():
    name = f"cold-test-{uuid4().hex}"
    start = time.monotonic() + 0.5
    processes = [worker("cold", name, start_at=start) for _ in range(8)]
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(collect, processes))
        assert len({result["pid"] for result in results}) == 8
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=3)
        SurveyPublicKeyCache(name, 128).unlink()


def test_eight_workers_never_mix_surveys_versions_or_key_pairs(caches):
    cache = caches(7)  # force frequent collisions
    start = time.monotonic() + 0.5
    processes = [worker("stress", cache.name, capacity=7, writer=i < 4, start_at=start) for i in range(8)]
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            assert all(result["ok"] for result in pool.map(collect, processes))
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=3)


def test_threads_and_separately_attached_handles_copy_complete_pairs(caches):
    first = caches(1)
    second = SurveyPublicKeyCache(first.name, 1)

    def run(index):
        cache = (first, second)[index % 2]
        for i in range(1000):
            encryption, linkage = (ENCRYPTION, LINKAGE) if i % 2 else (LINKAGE, ENCRYPTION)
            cache.insert(42, 1, 1, encryption, linkage)
            result = cache.get(42, 1)
            assert result in (None, (1, ENCRYPTION, LINKAGE), (1, LINKAGE, ENCRYPTION))

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(run, range(8)))


@pytest.mark.parametrize("mode", ["no_files", "fork"])
def test_shared_memory_needs_no_files_and_survives_fork(caches, mode):
    cache = caches()
    assert collect(worker(mode, cache.name))["ok"]


def test_geometry_mismatch_preserves_existing_values(caches):
    cache = caches()
    cache.insert(42, 1, 1, ENCRYPTION, LINKAGE)
    with pytest.raises(ValueError, match="capacity mismatch"):
        SurveyPublicKeyCache(cache.name, 129)
    assert cache.get(42, 1) == (1, ENCRYPTION, LINKAGE)


def test_unlink_keeps_attached_workers_alive_but_new_workers_start_empty(caches):
    first = caches()
    first.insert(42, 1, 1, ENCRYPTION, LINKAGE)
    first.unlink()
    second = SurveyPublicKeyCache(first.name, 128)
    try:
        assert first.get(42, 1) == (1, ENCRYPTION, LINKAGE)
        assert second.get(42, 1) is None
    finally:
        second.unlink()


@pytest.mark.parametrize("capacity", [0, -1, 1_000_001, 2**64])
def test_bad_capacity(capacity):
    with pytest.raises((ValueError, OverflowError)):
        SurveyPublicKeyCache(f"invalid-{uuid4().hex}", capacity)


@pytest.mark.parametrize("survey,version", [(0, 1), (-1, 1), (2**63, 1), (1, 0), (1, -1), (1, 32768)])
def test_bad_identity(caches, survey, version):
    cache = caches()
    with pytest.raises((ValueError, OverflowError)):
        cache.get(survey, version)


@pytest.mark.parametrize("ttl", [0, -1, float("nan"), float("inf"), 31_536_001])
def test_bad_ttl(caches, ttl):
    cache = caches()
    with pytest.raises(ValueError):
        cache.insert(42, 1, 1, ENCRYPTION, LINKAGE, ttl=ttl)
    assert cache.get(42, 1) is None


@pytest.mark.parametrize("size", [0, 32, 1215, 1217])
@pytest.mark.parametrize("field", ["encryption", "linkage"])
def test_fixed_key_sizes(caches, size, field):
    cache = caches()
    encryption, linkage = (b"x" * size, LINKAGE) if field == "encryption" else (ENCRYPTION, b"x" * size)
    with pytest.raises(ValueError):
        cache.insert(42, 1, 1, encryption, linkage)


def test_invalid_protocol_digest_and_readonly_properties(caches):
    cache = caches()
    with pytest.raises(ValueError, match="protocol_version"):
        cache.insert(42, 1, 2, ENCRYPTION, LINKAGE)
    with pytest.raises(ValueError, match="32 bytes"):
        cache.get(42, 1, expected_digest=b"bad")
    with pytest.raises(AttributeError):
        cache.capacity = 2  # pyright: ignore[reportAttributeAccessIssue]
    with pytest.raises(TypeError):
        SurveyPublicKeyCache("no-directory", directory="/tmp")  # pyrefly: ignore[unexpected-keyword]  # noqa: S108


@pytest.mark.parametrize("name", ["", "..", "a/b", "x" * 65])
def test_invalid_names(name):
    with pytest.raises(ValueError):
        SurveyPublicKeyCache(name, 1)
