---
title: "Submission timing analysis, 8 December 2026"
aliases:
  - "Submission timing analysis, 8 December 2026"
document_type: reference
status: draft
authority: working
verified_evidence_digest: null
last_edited: 2026-12-30
tags: [backend]
related_code: []
change_triggers: []
related_docs: ["Engineering research"]
---

# Submission timing analysis, 8 December 2026

> Historical measurements. Commands and results describe the recorded checkout. See [current performance tooling](../../project-knowledge/backend/implementation/api-performance.md).

> **Historical.** Measured with the respondent latency harness, retired on
> 10 December 2026 (see git history for `tests/test_submission_latency.py`).
> The findings stand; the commands below no longer run. Current latency
> testing: [API latency](../../project-knowledge/backend/implementation/api-latency.md).

Most normal local latency comes from database/driver exchanges, transaction
completion, and Python work constructing and processing SQLAlchemy queries.
Warm hybrid cryptography is a small part. Occasional large outliers in this
benchmark are predominantly process-wide garbage-collection pauses.

Production behavior and settings were not changed for this investigation.

## Measurement

The existing HTTP/PostgreSQL benchmark now has an optional request-local profiler
in `tests/latency_profiling.py`. It times the outer ASGI request, framework stages,
service/repository calls, SQLAlchemy ORM methods, actual dialect execution,
pool checkout/pre-ping, commit/rollback, definitions, JWT operations, KMS and
native HPKE calls. Nested spans have inclusive and exclusive durations. Only
exclusive durations are additive; each measured request checks that those times
sum exactly to the outer server span. GC is a separate overlapping annotation,
recorded through process-wide callbacks, including GC triggered by another thread.

The main runs used PostgreSQL 17.10, 1/50/200 fields, three warmups and 40 samples
per entry scenario, with 320 samples each for snapshot insertion and replacement
per survey size. A separate run used the same sizes without instrumentation.
At 50 fields, the profiled/unprofiled median differences for resolve, public
start, returning authenticated start and snapshot insertion were respectively
+0.25, +0.59, -0.05 and +0.16 ms. These differences include machine/run variation;
they do not isolate pure timer overhead. Detailed CPU profiling was a separate,
more intrusive run and is not used for the headline timings.

All timings include a real local PostgreSQL connection and HTTP over loopback.
Auth0 is substituted; KMS uses local authenticated wrapping. OpenTelemetry is
disabled. Real provider, browser/WAN/TLS and production telemetry costs remain
unmeasured. Tests are sequential, so they do not establish pool contention or
performance under load. No payloads, credentials, SQL parameters or keys are
recorded by the profiler.

## Typical 50-field requests

Times below are medians in milliseconds from the GC-observed run. Component
medians do not sum exactly to the independently measured HTTP median.

| Component | Resolve general link | Start public, new browser | Start authenticated invitation, recognised browser | Save snapshot |
| --- | ---: | ---: | ---: | ---: |
| SQLAlchemy / query construction | 0.97 | 2.25 | 3.40 | 0.64 |
| SQL execution and driver waits | 0.68 | 1.50 | 1.55 | 0.59 |
| Commit / rollback | 0.27 | 1.22 | 1.25 | 1.18 |
| Pool health check | 0.72 | 0.73 | 0.74 | 0.73 |
| Definitions / credentials / snapshot serialization | 0 | 0.56 | 0.43 | 0.85 |
| Cryptography and local KMS | 0 | 0.35 | 0.33 | 0.20 |
| Framework and remaining workflow | 0.50 | 0.70 | 0.68 | 0.45 |
| HTTP client / loopback residual | 0.53 | 0.67 | 0.67 | 0.64 |
| **Full HTTP median** | **3.73** | **8.13** | **9.12** | **5.37** |

The ORM/query category includes statement/alias construction, ORM result handling,
compilation/cache-key work, flush and transaction/session machinery. Repository
exclusive time is outside its nested ORM/database calls. A separate cProfile run
identified SQLAlchemy alias adaptation, column proxy construction, coercions and
cache-key generation among the Python costs. This supports investigating reuse
of parameterized statement templates and aliases; it does not establish how much
an implementation of that change would save.

The SQL/driver category is wall time around the dialect's execution call. It
includes driver/preparation/implicit-transaction work and waiting on PostgreSQL;
it is not isolated server-side query CPU. The client/loopback residual includes
client request work, Uvicorn/transport and scheduling/boundary differences.
There was no material pool-queue wait in this sequential run.

## Hidden exchanges in a one-statement request

Both pools set `pool_pre_ping=True` in `app/database/config.py`. In the installed
asyncpg dialect, a ping on a connection outside a transaction explicitly begins
a transaction, sends a probe, and rolls it back. Those operations bypass the
SQLAlchemy cursor-event SQL counter. Actual statement execution also has
transaction and driver exchanges outside the statement-count metric.

The measured ping was about 0.7–0.8 ms per warm checkout. A diagnostic benchmark
with pre-ping disabled reduced resolve's median from 3.53 to 2.76 ms and snapshot
insertion from 5.36 to 4.56 ms in the corresponding 50-field runs. Write commits
separately cost about 1.2 ms, with occasional longer commits. These are real
durable PostgreSQL transactions; fsync and synchronous commit remain enabled.
Read-only resolution also finishes its implicit read transaction with a rollback.

This explains why removing application SELECTs does not remove all database
latency. The pre-ping toggle was diagnostic; connection-health policy is unchanged.

## Cryptography, definitions and survey size

For warm 50-field starts, median key generation was approximately 0.09 ms, native
HPKE sealing 0.08 ms and Ed25519 signing 0.04 ms. The material-generation call,
including local linkage-key recovery and framing, was approximately 0.31 ms.
For saves, HPKE sealing was approximately 0.08 ms and JWT signature verification
0.07 ms. These native operations do not explain most of the local request time.

| Work | 1 field | 50 fields | 200 fields |
| --- | ---: | ---: | ---: |
| Start: compile survey definitions | 0.03 ms | 0.43 ms | 1.09 ms |
| Save: full credential verification, inclusive | 0.26 ms | 0.75 ms | 2.45 ms |
| Save: snapshot serialization | 0.01 ms | 0.11 ms | 0.41 ms |
| Save: native HPKE seal | 0.08 ms | 0.08 ms | 0.09 ms |

`compile_definitions()` validates the complete published survey and constructs
answer definitions on every start. Each save parses the JWT and reconstructs
its signed definitions, validates claims/answers and serializes the snapshot.
That work grows with survey size. Credential verification's inclusive timing
contains its nested parsing, model validation and signature check; it must not
be added again to the component table.

Unprofiled snapshot insertion medians grew from 4.39 ms at one field to 5.20 ms
at 50 and 7.83 ms at 200. Response size also grows: start returns approximately
3.4, 25.8 and 94.5 KiB respectively. Real client networks may make that material.

## Garbage collection explains the largest observed spikes

Examples from the GC-observed runs:

| Request | HTTP duration | Overlapping GC |
| --- | ---: | ---: |
| Resolve general link, 1-field survey | 74.92 ms | 71.12 ms |
| Start public, recognised browser, 50 fields | 105.43 ms | 96.86 ms |
| Insert snapshot, 200 fields | 102.01 ms | 92.69 ms |
| First start, 200 fields | 107.76 ms | 87.86 ms |

These were generation-2 collections. Smaller collections also added a few
milliseconds to some requests. GC can pause the process while the request is in
query construction, validation or even awaiting I/O, so an unannotated timer can
misattribute a pause to whatever operation happened to be active.

A short diagnostic disabled automatic GC, restored it afterward, and retained
the production database settings. Across 2,720 warmed 50-field requests, GC
overlap was zero and the worst request was 22.31 ms. The enabled 50-field run had
1,360 warmed requests and a worst duration of 105.43 ms. The absence of those
large spikes in the longer diagnostic supports the callback measurements;
it does not establish a production maximum or recommend disabling GC.

This is a shared pytest/server/client process retaining measurement objects.
Its heap and GC behavior differ from a production worker. Repeated statement and
definition construction are allocation candidates worth investigating, but an
allocation/heap investigation would be needed to attribute GC pressure precisely.

## External services can dominate production starts

A separate simulated 25 ms delay per KMS call moved warm public starts from
about 8 ms to 33–34 ms. The first start, which makes three KMS calls while
provisioning keys, took about 101 ms in that run. Resolves, verification and saves
make no KMS calls and retained approximately their previous timings.

This is a controlled simulation, not an AWS measurement. Warm starts have one
awaited KMS decrypt, so real KMS latency adds directly to the critical path.
Actual Auth0 verification/discovery and deployment networking need separate
production measurements.

## Next targets suggested by the evidence

1. Reuse parameterized SQLAlchemy statement shapes/aliases to reduce query
   construction and allocation, while retaining live access/identity checks.
2. Investigate preparing definitions once per immutable survey version rather
   than reconstructing the complete survey on every start.
3. Evaluate the connection-health policy against the deployment's pool/proxy
   behavior; its per-checkout cost is measurable even on loopback.
4. For larger surveys, examine repeated credential definition parsing/validation
   on saves and the size of the returned survey plus JWT.
5. Measure provider calls and GC in a production-shaped worker before assigning
   production latency budgets or changing lifecycle policies.

## Reproducing the profiles

```bash
FLOWFORM_RUN_SUBMISSION_LATENCY=1 \
FLOWFORM_LATENCY_PROFILE=1 \
FLOWFORM_LATENCY_FIELDS=1,50,200 \
FLOWFORM_LATENCY_SAMPLES=40 \
FLOWFORM_LATENCY_REPORT=.artifacts/submission-profile-detailed-gc.json \
uv run pytest -q -s --disable-warnings tests/test_submission_latency.py
```

Omit `FLOWFORM_LATENCY_PROFILE` for an uninstrumented control. Additional controls:

| Variable | Purpose |
| --- | --- |
| `FLOWFORM_LATENCY_POOL_PRE_PING=0` | Test-only pool setting override |
| `FLOWFORM_LATENCY_DISABLE_GC=1` | Requires profiling; disables automatic GC during the test, restores prior enabled state afterward |
| `FLOWFORM_LATENCY_KMS_DELAY_MS=25` | Simulated latency per local KMS call |
| `FLOWFORM_LATENCY_CPROFILE_REPORT=.artifacts/submission-latency-cpu.prof` | Requires profiling; more intrusive CPU/call profiling, use one survey size |

Raw reports and the generated figure remain in the ignored `.artifacts/` directory:
`submission-profile-control.json`, `submission-profile-detailed-gc.json`,
`submission-profile-no-ping.json`, `submission-profile-no-gc.json`,
`submission-profile-kms25.json`, `submission-latency-cpu.prof`,
`submission-profile-summary.json` and `submission-timing-breakdown.png`.
