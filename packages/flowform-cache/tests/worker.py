"""Independent-process test worker. Values are synthetic, never real keys."""

import hashlib
import json
import os
import resource
import signal
import sys
import time

from flowform_cache import SharedKeyCache

mode, directory, raw_options = sys.argv[1:]
options = json.loads(raw_options)
while time.monotonic() < options.get("start_at", 0):
    time.sleep(0.001)

if mode == "allocation_failure":
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE, (1024, 1024))
    try:
        SharedKeyCache("shared", 128, directory=directory)
    except OSError:
        print(json.dumps({"ok": True}))
        sys.exit(0)
    raise AssertionError("allocation above the file-size limit unexpectedly succeeded")

cache = SharedKeyCache("shared", options.get("capacity", 128), directory=directory)

if mode == "cold":
    # Contention is intentionally a miss; startup itself must succeed in all
    # workers without requiring competing writes to win the same slot.
    assert cache.get("missing") is None
    print(json.dumps({"ok": True, "pid": os.getpid()}))
elif mode == "read":
    expected = options.get("value")
    actual = cache.get(options.get("identifier", "probe"))
    assert actual == (bytes.fromhex(expected) if expected is not None else None)
    print(json.dumps({"ok": True}))
elif mode == "stress":
    keys = [
        (f"tenant/7/survey/{i}/key/3", hashlib.sha256(str(i).encode()).digest())
        for i in range(32)
    ]
    hits = writes = 0
    for i in range(10_000):
        name, value = keys[i % len(keys)]
        if options.get("writer"):
            writes += cache.set(name, value)
        result = cache.get(name)
        assert result is None or result == value
        hits += result is not None
    assert hits > 0
    print(
        json.dumps({"ok": True, "hits": hits, "writes": writes, "iterations": 10_000})
    )
elif mode == "fork":
    # This worker is single threaded before fork; the outer pytest process uses
    # exec-based children and a watchdog rather than forking its own test runtime.
    child = os.fork()
    if child == 0:
        try:
            cache.get("probe")
        except ValueError as error:
            os._exit(0 if "after fork" in str(error) else 2)
        os._exit(3)
    _, status = os.waitpid(child, 0)
    assert os.waitstatus_to_exitcode(status) == 0
    print(json.dumps({"ok": True}))
else:
    raise ValueError(mode)
