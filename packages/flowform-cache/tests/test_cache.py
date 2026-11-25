import concurrent.futures
import ctypes
import fcntl
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest
from flowform_cache import SharedKeyCache

WORKER = Path(__file__).with_name("worker.py")


class Flock(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_short),
        ("whence", ctypes.c_short),
        ("start", ctypes.c_longlong),
        ("length", ctypes.c_longlong),
        ("pid", ctypes.c_int),
    ]


def hold(file, offset):
    held = Flock(fcntl.F_WRLCK, os.SEEK_SET, offset, 1, 0)
    # Linux UAPI value; some CPython builds omit this GNU-extension name.
    fcntl.fcntl(file.fileno(), getattr(fcntl, "F_OFD_SETLK", 37), bytes(held))


@pytest.fixture
def directory():
    with tempfile.TemporaryDirectory(
        prefix="flowform-cache-test-", dir="/dev/shm"
    ) as root:
        yield Path(root) / "private"


def worker(mode, directory, **options):
    return subprocess.Popen(
        [sys.executable, str(WORKER), mode, str(directory), json.dumps(options)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def collect(process):
    try:
        stdout, stderr = process.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate(timeout=3)
        pytest.fail("native cache worker exceeded the external watchdog")
    assert process.returncode == 0, stderr
    return json.loads(stdout)


def test_collision_delete_and_isolation(directory):
    cache = SharedKeyCache("keys", 1, directory=directory)
    other = SharedKeyCache("other", 1, directory=directory)
    assert cache.get("tenant/1/survey/2/key/3") is None
    assert cache.set("tenant/1/survey/2/key/3", b"a" * 32)
    assert other.get("tenant/1/survey/2/key/3") is None
    assert cache.set("tenant/2/survey/2/key/3", b"b" * 32)
    assert cache.get("tenant/1/survey/2/key/3") is None
    assert not cache.delete("tenant/1/survey/2/key/3")
    assert cache.get("tenant/2/survey/2/key/3") == b"b" * 32
    assert cache.delete("tenant/2/survey/2/key/3")
    assert cache.get("tenant/2/survey/2/key/3") is None
    assert (directory / "keys.map").read_bytes()[4096 + 8 : 4096 + 112] == bytes(104)
    assert cache.capacity == 1
    assert "b'bbbb" not in repr(cache)


def test_expiry_and_reuse_in_independent_processes(directory):
    cache = SharedKeyCache("shared", 128, directory=directory)
    assert cache.set("probe", b"a" * 32, ttl=30)
    assert collect(worker("read", directory, value=(b"a" * 32).hex()))["ok"]
    assert cache.set("probe", b"b" * 32, ttl=0.03)
    time.sleep(0.06)
    assert cache.get("probe") is None
    assert collect(worker("read", directory))["ok"]


@pytest.mark.parametrize("round_number", range(3))
def test_eight_worker_cold_initialization(directory, round_number):
    # Separate directories exercise fresh publication on each round.
    directory = directory.with_name(f"cold_{round_number}")
    start = time.monotonic() + 1
    processes = [worker("cold", directory, start_at=start) for _ in range(8)]
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(collect, processes))
    assert len({r["pid"] for r in results}) == 8


def test_eight_process_reads_updates_and_collisions(directory):
    cache = SharedKeyCache("shared", 128, directory=directory)
    for i in range(32):
        cache.set(
            f"tenant/7/survey/{i}/key/3", hashlib.sha256(str(i).encode()).digest()
        )
    start = time.monotonic() + 1
    processes = [
        worker("stress", directory, writer=i < 4, start_at=start) for i in range(8)
    ]
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(collect, processes))
    assert sum(r["iterations"] for r in results) == 80_000
    assert all(r["ok"] and r["hits"] > 0 for r in results)


def test_shared_object_and_separate_objects_in_threads(directory):
    caches = [SharedKeyCache("threaded", 1, directory=directory) for _ in range(2)]
    values = (b"\xaa" * 32, b"\x55" * 32)

    def run(index):
        cache = caches[index % 2]
        hits = 0
        for i in range(3000):
            cache.set("key", values[i % 2])
            value = cache.get("key")
            assert value is None or value in values
            hits += value is not None
        return hits

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        assert all(hits > 0 for hits in pool.map(run, range(4)))


def test_busy_slot_misses_without_blocking_other_slots(directory):
    cache = SharedKeyCache("busy", 16, directory=directory)
    target = "key/0"
    slot = int.from_bytes(hashlib.sha256(target.encode()).digest()[:8], "little") % 16
    different = next(
        f"key/{i}"
        for i in range(1, 100)
        if int.from_bytes(hashlib.sha256(f"key/{i}".encode()).digest()[:8], "little")
        % 16
        != slot
    )
    assert cache.set(target, b"t" * 32)
    assert cache.set(different, b"d" * 32)
    with (directory / "busy.lock").open("r+b") as lock:
        hold(lock, slot + 1)
        start = time.monotonic()
        assert cache.get(target) is None
        assert not cache.set(target, b"u" * 32)
        assert cache.get(different) == b"d" * 32
        assert time.monotonic() - start < 0.5
    assert cache.set(target, b"u" * 32)
    assert cache.get(target) == b"u" * 32


def test_initialization_lock_has_a_deadline(directory):
    directory.mkdir(mode=0o700)
    fd = os.open(directory / "startup.lock", os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(fd, "r+b") as lock:
        hold(lock, 0)
        start = time.monotonic()
        with pytest.raises(BlockingIOError):
            SharedKeyCache("startup", 1, directory=directory)
        assert 0.9 <= time.monotonic() - start < 3
    cache = SharedKeyCache("startup", 1, directory=directory)
    assert cache.set("key", b"a" * 32)


def test_allocation_failure_does_not_publish_a_mapping(directory):
    assert collect(worker("allocation_failure", directory))["ok"]
    assert not (directory / "shared.map").exists()
    assert not list(directory.glob("*.tmp"))
    cache = SharedKeyCache("shared", 128, directory=directory)
    assert cache.set("key", b"a" * 32)
    assert cache.get("key") == b"a" * 32


def test_damaged_value_is_a_miss(directory):
    cache = SharedKeyCache("corrupt", 1, directory=directory)
    assert cache.set("key", b"x" * 32)
    # No cache calls race this deliberately altered test-only record.
    with (directory / "corrupt.map").open("r+b") as file:
        file.seek(4096 + 40)
        file.write(b"y")
    assert cache.get("key") is None
    assert cache.set("key", b"z" * 32)
    assert cache.get("key") == b"z" * 32


@pytest.mark.parametrize("damage", ["truncate", "stride", "boot"])
def test_damaged_layout_rejected_before_mapping(directory, damage):
    cache = SharedKeyCache("bad", 16, directory=directory)
    del cache  # No live mapping when the test changes file size.
    path = directory / "bad.map"
    with path.open("r+b") as file:
        if damage == "truncate":
            file.truncate(4096)
        else:
            file.seek(24 if damage == "stride" else 32)
            file.write(b"\xff" * 8)
    before = path.read_bytes()
    with pytest.raises(ValueError):
        SharedKeyCache("bad", 16, directory=directory)
    assert path.read_bytes() == before


def test_capacity_mismatch_preserves_existing_mapping(directory):
    original = SharedKeyCache("geometry", 1, directory=directory)
    original.set("key", b"v" * 32)
    with pytest.raises(ValueError):
        SharedKeyCache("geometry", 2, directory=directory)
    assert original.get("key") == b"v" * 32


def test_private_files_and_symlink_rejection(directory, tmp_path):
    cache = SharedKeyCache("permissions", 1, directory=directory)
    assert directory.stat().st_mode & 0o777 == 0o700
    assert all(p.stat().st_mode & 0o777 == 0o600 for p in directory.iterdir())
    del cache
    (directory / "permissions.map").chmod(0o644)
    with pytest.raises(PermissionError):
        SharedKeyCache("permissions", 1, directory=directory)
    target = tmp_path / "outside"
    target.write_bytes(b"untouched")
    (directory / "symlink.map").symlink_to(target)
    with pytest.raises(OSError):
        SharedKeyCache("symlink", 1, directory=directory)
    assert target.read_bytes() == b"untouched"
    directory.chmod(0o755)
    with pytest.raises(PermissionError):
        SharedKeyCache("new", 1, directory=directory)


def test_abandoned_initialization_does_not_publish_incomplete_data(directory):
    directory.mkdir(mode=0o700)
    # A killed initializer can leave a temporary inode but cannot rename it
    # before the header and allocation have completed.
    (directory / ".keys.123-456.tmp").write_bytes(b"partial header")
    cache = SharedKeyCache("keys", 16, directory=directory)
    assert cache.get("key") is None
    assert cache.set("key", b"k" * 32)
    assert cache.get("key") == b"k" * 32


@pytest.mark.parametrize("capacity", [0, -1, 1_000_001, 2**32])
def test_bad_capacity(directory, capacity):
    with pytest.raises((ValueError, OverflowError)):
        SharedKeyCache("invalid", capacity, directory=directory)


@pytest.mark.parametrize("ttl", [0, -1, float("nan"), float("inf"), 31_536_001])
def test_bad_ttl(directory, ttl):
    cache = SharedKeyCache("invalid", 1, directory=directory)
    with pytest.raises(ValueError):
        cache.set("key", b"v" * 32, ttl=ttl)
    assert cache.get("key") is None


@pytest.mark.parametrize("size", [0, 31, 33, 2**16])
def test_key_size_is_fixed(directory, size):
    cache = SharedKeyCache("invalid", 1, directory=directory)
    with pytest.raises(ValueError):
        cache.set("key", b"v" * size)


@pytest.mark.parametrize("name", ["", "..", "../../other", "a/b", "x" * 65])
def test_invalid_name_cannot_escape_directory(directory, name):
    with pytest.raises(ValueError):
        SharedKeyCache(name, 1, directory=directory)


def test_identifier_bounds_and_immutable_properties(directory):
    cache = SharedKeyCache("keys", 1, directory=directory)
    for identifier in ("", "x" * 4097):
        with pytest.raises(ValueError):
            cache.get(identifier)
    with pytest.raises(AttributeError):
        # Deliberately violate the read-only contract to check runtime enforcement.
        cache.capacity = 12  # pyright: ignore[reportAttributeAccessIssue]


def test_inherited_handle_requires_reopening_after_fork(directory):
    assert collect(worker("fork", directory))["ok"]
