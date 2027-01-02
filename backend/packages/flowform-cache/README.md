# FlowForm shared memory

The Linux Rust/PyO3 package provides two independent tables. They share
segment allocation, owner checks and robust process-shared slot locks.

## Live subscriptions

`SubscriptionRegistry(name)` maps a topic to listening worker IDs. Subscribe
when a worker gets its first viewer, renew during permission checks, and
unsubscribe when its last viewer leaves. Publishers look up one bucket with
`watchers(topic)`. Each of the 256 buckets holds 64 worker/topic leases.
Expired leases can be reused after two minutes. An occupied bucket never
evicts an active lease to admit a new viewer. When a worker's socket is full,
the publisher calls `mark_missed(topic, worker)`. That worker's next renewal
returns true, telling it to refresh its viewers. Each listening worker binds one
Unix datagram socket in the API's owner-only directory. Answers travel in
datagrams and stay out of the registry. Workers must share an IPC namespace,
effective UID and socket directory. Use `unlink()` only for deployment teardown.

## Survey public-key cache

The key cache holds survey encryption and linkage public keys. One fixed record holds both 1,216-byte profile-1 keys, their protocol
version, expiry and integrity fingerprint. The lookup identity is the numeric
`(survey_id, key_version)` pair, so rotating a survey's keys cannot make an old
access token select a different version.

Rust owns allocation, lookup, eviction, TTL and process synchronization. The
Python application supplies database values and performs database fallback on
misses. There are no key/blob variants or generic byte-value cache APIs.

```python
from flowform_cache import SurveyPublicKeyCache

cache = SurveyPublicKeyCache("flowform-api", capacity=1_000)
digest = cache.insert(survey_id, key_version, 1, encryption_public_key, linkage_public_key)
keys = cache.get(survey_id, key_version, expected_digest=digest)
# keys is None, or (protocol_version, encryption_public_key, linkage_public_key).
```

### Key cache operations

- `insert(survey_id, key_version, protocol_version, encryption_public_key,
  linkage_public_key, ttl=300.0) -> bytes`: return the 32-byte integrity
  fingerprint. If the slot is busy, skip caching but still return the caller's
  fingerprint, allowing access-token issuance to continue.
- `get(survey_id, key_version, *, expected_digest=None)`: return a copied pair
  and protocol version. Absence, expiry, contention, interrupted writes,
  corruption and an unexpected signed fingerprint are misses. Production
  session start always supplies the fingerprint from its verified access token.
- `delete(survey_id, key_version) -> bool`: invalidate and wipe a matching record;
  false means absent or busy.
- `unlink()`: remove this shared-memory name during deployment teardown. Existing
  handles remain valid until detached; subsequent opens create an empty segment.
  Do not unlink on individual worker shutdown, since newly started workers would
  otherwise attach to a separate cache.
- `public_keys_digest(survey_id, key_version, protocol_version,
  encryption_public_key, linkage_public_key) -> bytes`: the same fingerprint
  without needing a cache handle.

Identifiers follow the database's positive BIGINT/SMALLINT bounds. Only protocol
1 and its exact public-key sizes are supported. TTL must be finite, positive
and at most one year. Invalid input or OS errors raise exceptions; they are not
silently treated as misses. Capacity is 1–1,000,000, with a 1 GiB segment limit.

### Key cache layout and concurrency

The package uses **System V shared memory**, not mapped files. It creates no
files, directories or filesystem locks. Workers must use the same name,
capacity, effective UID and Linux IPC namespace. A SHA-256-derived IPC name is
used only when attaching; table operations select a slot using integer
arithmetic on survey ID and key version, then compare both identifiers exactly.
The complete name and layout are validated on attachment, so an IPC-name hash
collision fails startup rather than sharing another cache.

The segment is fixed at 256 header bytes plus 1,000 × 2,560-byte slots by default
(on Linux x86-64). A collision replaces one slot; expired slots are wiped when
read or overwritten. Each operation visits one slot, with no scan, background
cleanup, heap or expiration index. Memory stays bounded even for entries never
read again. Expired bytes can remain until that slot is reused or read.

Each slot has a nonblocking, process-shared robust pthread mutex. Contention is
a miss. A writer invalidates the record, copies both keys, then publishes it
before unlocking. If a process dies holding a slot, the next owner discards its
record and repairs the mutex. No spinning or blocking lock acquisition occurs
on the request path. Threads and independently spawned workers use the same
protocol; inherited handles also work after fork.

The creator initializes all mutexes before atomically publishing the header.
Other initializers wait at most one second. A creator killed before publication
can leave an incomplete segment; startup fails explicitly rather than hanging.
Remove that segment during deployment recovery (for example with Linux `ipcs`
and `ipcrm`) before restarting. An ordinary worker restart preserves the shared
cache. A segment persists until explicitly unlinked, its IPC namespace is
removed or the host reboots; dropping a handle only detaches it.

## Integrity boundary

SHA-256 is used for the **signed-token fingerprint**, not for table lookup. Rust
preserves the existing fingerprint: SHA-256 of the canonical MessagePack
five-item array `[survey_id, key_version, protocol_version, encryption_key,
linkage_key]`. It feeds that representation directly into SHA-256 without a
Python serialization or an intermediate encoded allocation. Reads verify the
stored keys and the expected fingerprint before returning either key.

Segments have owner-only (0600) permissions and contain public keys only. Other
same-UID processes and privileged processes remain inside the shared-memory
trust boundary. The cache never grants access: Python verifies access tokens,
checks account binding and performs the authoritative database/session work.
An eviction or miss adds a database read and cannot skip those checks.

## Build and validation

The API and its Docker image use one checked-in wheel for CPython 3.15 on
Linux x86-64 with glibc 2.28 or newer. Other platforms need a matching wheel
and CI coverage before deployment.

The package maintainer bumps the version in both Cargo.toml and pyproject.toml
for changes to shipped Rust or Python code, updates Cargo.lock and the package
uv.lock, and sets the new wheel filename in backend/pyproject.toml. From
`backend/`, run the following with Rust and uv installed.

```sh
cargo test --locked --manifest-path packages/flowform-cache/Cargo.toml --release
bash packages/flowform-cache/build-wheel.sh
uv run --locked python -m pytest packages/flowform-cache/tests tests/test_key_cache.py
```

Commit the replacement wheel and updated locks with the source. Cargo.lock
pins the Rust build. The package uv.lock supports standalone development.
The backend uv.lock pins the wheel path and digest for deployment. CI checks
the package lock and tests the installed backend wheel, including its version,
platform filename and digest. CI does not rebuild the binary.

Rust fault tests kill independent writers while locked, invalidated, half-copied
and published, and verify recovery. Python tests exercise spawned workers,
concurrent startup, contention, collisions, expiry, fixed record validation,
thread safety, fork inheritance and lifecycle teardown. Application tests check
signed-fingerprint compatibility and database fallback.
