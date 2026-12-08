# Submission latency integration test

The opt-in test starts an isolated PostgreSQL container, creates independent core
and response databases, seeds a published survey and links, and runs the real API
under Uvicorn. A synchronous HTTP client calls it over loopback TCP. The ordinary
test suite skips this test and does not start Docker.

Run from the repository root with Docker running:

```bash
FLOWFORM_RUN_SUBMISSION_LATENCY=1 uv run pytest -q -s --disable-warnings tests/test_submission_latency.py
```

This prints a latency table and writes `.artifacts/submission-latency.json`.
The Docker container and its anonymous volumes are removed when the fixture exits.
All databases are created inside that generated container; no existing database
URL or application `.env` database setting is used. The fixture supports the
Docker Desktop WSL CLI path when `docker` is absent from `PATH`.

## What is measured

Defaults: surveys with **1, 30 and 100 fields**, 3 unrecorded warmup iterations per
entry scenario, and 20 recorded starts per scenario. Every started session saves
its full answer set and then replaces it with a changed snapshot. Saves are pooled
across scenarios: 80 samples each for insertion and replacement per survey size.
The fields mix text, bounded integers and multiple-choice values.

| Row | Meaning |
| --- | --- |
| `first_start_with_key_provisioning` | First request to that API instance: new core pool and lazy survey-key provisioning; one sample |
| `first_save` | First snapshot write through that API instance's response pool; one sample |
| `start_public_new_browser` | Public slug, new anonymous browser, survey keys already present |
| `start_public_recognized_browser` | Public slug and an existing valid recognition cookie |
| `start_general_link` | Reusable general link and new anonymous browser |
| `start_assigned_link` | New single-use private assigned link for each attempt |
| `save_insert` | First complete snapshot for a new session, after pool warmup |
| `save_replace` | Higher-revision complete snapshot replacing the existing row |

Request timing starts immediately before the client serializes/sends JSON and
ends after it receives the response body. It includes HTTP, middleware, request
validation, signing/encryption where applicable, database work and commit. JSON
decoding by the test occurs afterward. Docker startup, database creation, schema
creation, seeding, API startup, and result verification are outside these timings.
The first-start row includes multiple initialization costs and is not an isolated
measurement of key generation. The measurements are sequential latency, not a
concurrent-load/throughput benchmark.

The JSON file contains raw samples plus n, median, p95 (nearest rank), minimum,
maximum, request size, per-database SQL counts/cursor timings, transaction events,
and KMS-call counts. It records Python/package versions and the actual PostgreSQL
version/image ID. It stores no answer bodies, JWTs, cookies, keys or database
credentials. The artifact directory is ignored by Git.

SQL counts come from SQLAlchemy cursor events; transaction counts are its
begin/commit/rollback events. These are not packet-level network-round-trip
counts. Driver preparation and pool health checks may add exchanges not visible
to those cursor hooks. Their elapsed cost still contributes to request latency.
Cursor timings include driver work around executing a statement and exclude some
transaction/pool work; subtracting them from request time does not isolate crypto.

## External-service boundaries

Repositories, PostgreSQL transactions, JWT signing/verification and hybrid
encryption/recovery are real. Auth0's SDK boundary is substituted and the measured
entry cases are anonymous. KMS is replaced with authenticated local AES-GCM
wrapping, preserving encryption-context checks. **No AWS network latency is
included in the default numbers.** TLS and a remote browser/network are also
outside this loopback HTTP test. Recognition-cookie requests explicitly supply
the cookie header because the production cookie is Secure and this local server
uses HTTP.

An optional delay models a chosen amount of latency per KMS call:

```bash
FLOWFORM_RUN_SUBMISSION_LATENCY=1 \
FLOWFORM_LATENCY_FIELDS=30 \
FLOWFORM_LATENCY_KMS_DELAY_MS=25 \
FLOWFORM_LATENCY_REPORT=.artifacts/submission-latency-kms25.json \
uv run pytest -q -s --disable-warnings tests/test_submission_latency.py
```

That delay is a simulation, not an AWS measurement. Initial survey provisioning
makes two KMS encrypt calls and one decrypt call; subsequent starts make one
decrypt call. Saves make none. The test asserts that each warmed save executes
one conditional response upsert and commits it, with zero core SQL/KMS calls.
An equal-revision retry must return 409. It finally reads the actual committed
row and decrypts it, checking its full answer collection and revision. Assigned
links are checked for persisted consumption.

## Controls

| Environment variable | Default |
| --- | --- |
| `FLOWFORM_RUN_SUBMISSION_LATENCY` | Unset; set `1` to run |
| `FLOWFORM_LATENCY_FIELDS` | `1,30,100` |
| `FLOWFORM_LATENCY_SAMPLES` | `20` per start scenario |
| `FLOWFORM_LATENCY_WARMUP` | `3` per scenario |
| `FLOWFORM_LATENCY_KMS_DELAY_MS` | `0` per call |
| `FLOWFORM_LATENCY_POSTGRES_IMAGE` | `postgres:17` |
| `FLOWFORM_LATENCY_REPORT` | `.artifacts/submission-latency.json` |
| `FLOWFORM_DOCKER` | Auto-detected Docker executable |

Docker must expose published ports on the local machine. The test uses one real
PostgreSQL instance with two databases and its ordinary disk-backed container
volume; it does not turn off fsync or synchronous commit. Match the image and
machine/load when comparing runs. There are no hard latency assertions: normal
machine contention should not become a flaky correctness failure.
