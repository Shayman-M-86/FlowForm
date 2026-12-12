"""Independent cache workers, supervised by the parent test's watchdog."""

import json
import os
import resource
import sys
import time

from flowform_cache import SurveyPublicKeyCache

mode, name, encoded = sys.argv[1:]
options = json.loads(encoded)
while time.monotonic() < options.get("start_at", 0):
    time.sleep(0.001)

if mode == "no_files":
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
cache = SurveyPublicKeyCache(name, options.get("capacity", 128))
if mode == "cold":
    assert cache.get(42, 1) is None
elif mode == "read":
    assert cache.get(42, 1) == (1, b"a" * 1216, b"b" * 1216)
elif mode in ("no_files", "fork"):
    digest = cache.insert(42, 1, 1, b"a" * 1216, b"b" * 1216)
    if mode == "fork":
        child = os.fork()
        if child == 0:
            # One single-threaded worker before fork; inherited shared-memory
            # mutexes and memory remain usable, without reopening file handles.
            assert cache.get(42, 1, expected_digest=digest) == (1, b"a" * 1216, b"b" * 1216)
            cache.insert(42, 2, 1, b"c" * 1216, b"d" * 1216)
            os._exit(0)
        _, status = os.waitpid(child, 0)
        assert os.waitstatus_to_exitcode(status) == 0
        assert cache.get(42, 2) == (1, b"c" * 1216, b"d" * 1216)
    else:
        assert cache.get(42, 1, expected_digest=digest) is not None
elif mode == "stress":
    hits = 0
    for i in range(5000):
        survey, version = i % 16 + 1, i % 3 + 1
        byte = (survey + version) % 250
        encryption, linkage = bytes([byte]) * 1216, bytes([byte + 1]) * 1216
        if options.get("writer"):
            cache.insert(survey, version, 1, encryption, linkage)
        result = cache.get(survey, version)
        assert result is None or result == (1, encryption, linkage)
        hits += result is not None
    assert hits > 0
else:
    raise ValueError(mode)
print(json.dumps({"ok": True, "pid": os.getpid()}))
