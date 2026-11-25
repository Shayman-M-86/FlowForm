# FlowForm shared key cache

A standalone Rust/PyO3 package for sharing 32-byte keys between independent
Python workers on the same Linux host. It uses private tmpfs mappings, fixed-size
records, per-slot locks, atomic publication, and TTL. It has no Litestar or
application dependencies.

The API installs it as a runtime dependency from the prebuilt wheel in `wheels/`
(manylinux_2_28, x86_64, CPython 3.14), so installing the API needs no Rust
toolchain. After changing the Rust or Python sources, run `./build-wheel.sh`
(needs `cargo` and `uv`) to rebuild the wheel and refresh the API's lock file.
Other platforms, such as ARM64 or free-threaded Python, need their own wheel.

```python
from flowform_cache import SharedKeyCache

cache = SharedKeyCache(name="flowform_keys", capacity=10_000)

# Include the tenant, resource, and authoritative key version.
identifier = f"tenant/{tenant_id}/survey/{survey_id}/key/{key_version}"
key = cache.get(identifier)
if key is None:
    key = await key_service.get_key(survey_id, key_version)
    cache.set(identifier, key, ttl=300)
```

The source service in this example belongs to the application. A failed cache
insertion does not prevent the application from returning the key it just fetched.
There is no built-in source client, retry loop, or single-flight coordination.

**API**

| Operation | Contract |
| --- | --- |
| `SharedKeyCache(name, capacity=10_000, *, directory=None)` | Open or create a named mapping. Same-name workers must use the same directory and capacity. Initialize once per worker after any fork. |
| `get(identifier: str) -> bytes \| None` | Copy an intact unexpired key, or return `None` for an empty, busy, invalid, corrupted, or colliding slot. |
| `set(identifier: str, key: bytes, ttl=300.0) -> bool` | Store exactly 32 bytes; return `False` if the slot is busy. A collision replaces the existing entry. |
| `delete(identifier: str) -> bool` | Invalidate and zero the matching payload; return `False` if busy or absent. It does not delete a colliding identifier. |
| `name`, `capacity` | Read-only properties. Capacity is the number of slots. |

Identifiers contain 1–4096 UTF-8 bytes. Names contain 1–64 ASCII letters, digits,
underscores, or hyphens, starting with a letter or digit. Capacity is 1–1,000,000;
TTL must be finite, positive, and no more than 31,536,000 seconds. Invalid input or
an incompatible existing format raises `ValueError` (negative integer capacity
may raise `OverflowError`). OS and permission failures raise `OSError` subclasses.
Applications can handle those errors when treating an unavailable cache as optional.

Calls are synchronous, with no `await` on `get`, `set`, or `delete`. Slot operations
make one nonblocking lock attempt and never spin waiting for an owner. Native work
releases the GIL using [PyO3's `Python::detach`](https://pyo3.rs/v0.29.3/parallelism).
It still occupies the calling thread while hashing, copying, and making syscalls;
this is not an asynchronous I/O API. Constructor lock acquisition retries for at
most one second, then raises `BlockingIOError`; construct at worker startup.

**Concurrency and interrupted writes**

Each slot has a process-local `try_lock` mutex and a Linux
[open-file-description byte-range lock](https://man7.org/linux/man-pages/man2/F_OFD_SETLK.2const.html).
The mutex coordinates threads using the same object. OFD locks also coordinate
independent objects in one process and independent worker processes. Readers take
a shared OS lock; writers take an exclusive one. Different slots remain usable
when one is busy. Only initialization uses a cache-wide lock.

A writer builds its new payload privately, acquires the slot, stores an invalid
atomic flag and a full fence, copies the payload, then stores a committed flag
with release ordering. Every ordinary payload read and write is protected by slot
locks. There is no speculative seqlock read of concurrently mutated bytes.

If a writer dies before invalidation, the old complete entry remains. If it dies
during the copy, the entry stays invalid and readers miss. After publication,
readers can copy the complete new entry. The kernel releases the dead process's
OFD locks once the final reference to its open description closes. The next
worker can overwrite an invalid slot without recovering a user-space owner flag.
A live paused writer causes misses rather than waiting readers.

SHA-256 checksums detect accidental payload damage, and the full 256-bit identifier
digest is compared on every hit. The checksum is not authentication against a
process allowed to write the mapping. Format and geometry are validated before
mapping; runtime offsets come from validated local state, not mutable shared
header fields.

**Storage and lifecycle**

The default directory is `/dev/shm/flowform-keys-<effective-uid>` with mode `0700`.
Each name uses a `0600` mapping file and a `0600` lock file. Symlinks, hard-linked
files, foreign ownership, and broader permissions are rejected. A directory
override must also be private and on tmpfs, so this API does not silently place
plaintext keys on a persistent filesystem.

Initialization allocates a temporary inode, reserves its pages, writes its header,
and atomically renames it into place under the initialization lock. An interrupted
initializer may leave a temporary file but cannot expose a partially initialized
mapping. Existing published files are never truncated or resized, including on a
capacity mismatch. Allocation failure raises before publication. Header metadata
includes a schema version, slot geometry, and host boot identity. TTL uses Linux
`CLOCK_BOOTTIME`, shared across processes and including suspend time.

| Per-slot field | Bytes |
| --- | --- |
| Atomic publication flag | 8 |
| SHA-256 identifier digest | 32 |
| Key | 32 |
| Expiry in nanoseconds | 8 |
| Payload checksum | 32 |
| Padding | 16 |
| Total | 128 |

The mapping is `4096 + capacity * 128` bytes: approximately 1.225 MiB for 10,000
slots, plus per-worker mutexes and small Python/Rust handle overhead. This is a
direct-mapped disposable cache: different identifiers may evict each other, so
10,000 slots do not promise retention of 10,000 distinct keys. No allocator,
linked list, or Python object serialization is shared between workers.

Dropping a cache object unmaps its memory and closes its descriptors. Named files
remain for other workers and restarts; destruction does not unlink them. Use names
scoped to the application and deployment. Remove obsolete mappings, lock files,
and abandoned temporary files only after every worker using that name has stopped.
Use a new name to change capacity or format while another deployment is active.

Open a fresh cache in every worker after fork. An inherited object is rejected
before accessing its inherited mutexes. Do not fork while a cache operation is
running: inherited OFD references can retain a parent's locks. Workers must share
the same tmpfs directory/inodes and effective user to share this cache; this is
not a distributed cache.

Plaintext keys are accessible to trusted processes under that user. All users of
these files must follow the locking protocol and must not truncate or replace
files while mappings are live. The package does not defend against a same-user
process deliberately altering memory or bypassing locks. Mapping pages are marked
`MADV_DONTDUMP`; Python byte copies have separate lifetimes. Expiry makes a key
unreadable through the API but does not immediately wipe its physical bytes.
Deletion and overwrite clear or replace the slot; neither can erase copies already
returned to Python. Tmpfs may swap according to host policy.

**Build and test**

Requires Linux with native 64-bit atomics, OFD locks, tmpfs, Python 3.14+, and a Rust
toolchain on `PATH`. From the repository root:

```sh
uv sync --project packages/flowform-cache --group dev
uv run --project packages/flowform-cache python -m pytest
PYO3_PYTHON="$(pwd)/packages/flowform-cache/.venv/bin/python" \
  cargo test --manifest-path packages/flowform-cache/Cargo.toml --release
cargo fmt --manifest-path packages/flowform-cache/Cargo.toml --check
cargo clippy --manifest-path packages/flowform-cache/Cargo.toml --all-targets -- -D warnings
uv build --project packages/flowform-cache --wheel
```

The package has its own `uv.lock`, `Cargo.lock`, and virtual environment. The
repository's development dependency group also installs it editably into the root
`.venv`, which VS Code uses. Run `uv sync` at the repository root to install that
development environment; the Rust toolchain must be on `PATH` when building.
Select `.venv/bin/python` as the VS Code interpreter. The package remains an
independent project referenced through a local path source.
[uv cache keys](https://docs.astral.sh/uv/concepts/cache/)
include the Rust source so an editable install rebuilds when native code changes.
Build wheels on the deployment target or in a suitable wheel-building environment;
the local Linux wheel does not establish compatibility with every Linux distribution.

**Validation on 23 November 2026**

On Python 3.14.1 and Linux x86_64 under WSL2:

- 37 Python tests passed, covering normal use, expiry, restarts, collisions,
  private files, symlink rejection, allocation failure, initialization deadlines,
  format corruption, invalid settings, fork
  rejection, threaded access, three fresh eight-worker startups, and 80,000
  concurrent workload iterations across eight processes.
- Three Rust tests passed, including deterministic process termination before
  invalidation, after invalidation, midway through a 32-byte key's record copy,
  and after publication. Each trial verified a complete key or miss and successful
  subsequent insertion. Panic unwinding also released the OS lock and left an
  invalid partial record. One ignored Rust test is the child-process helper
  explicitly invoked by the writer-death test, not an omitted scenario.
- Rust Clippy and Python lint checks passed. A CPython 3.14 Linux wheel built.

These checks establish the observed behavior on this platform, not a formal proof
or a performance benchmark. ARM64 and free-threaded Python have not been tested.
Application-level key fetching, authorization, source failures, and deployment
integration remain with FlowForm. The API's pre-existing test results remain
37 passed and two failures: Auth0 outage status and missing authorization trace
attributes. No application code was changed by this package.
