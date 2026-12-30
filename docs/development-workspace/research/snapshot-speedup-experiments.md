---
title: "Small snapshot speedup experiments, 8 December 2026"
aliases:
  - "Small snapshot speedup experiments, 8 December 2026"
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

# Small snapshot speedup experiments, 8 December 2026

> Historical measurements. Commands and results describe the recorded checkout. See [current performance tooling](../../project-knowledge/backend/implementation/api-performance.md).

> **Historical.** Measured with the respondent latency harness, retired on
> 10 December 2026 (see git history for `tests/test_submission_latency.py`).
> The findings stand; the commands below no longer run. Current latency
> testing: [API latency](../../project-knowledge/backend/implementation/api-latency.md).

Three additional test-only opportunities now accompany the reusable ORM upsert:
SQLAlchemy Core execution, fixed bound driver SQL, and the existing single-query
connection probe combined with driver SQL. Production code and dependencies were
not changed for these experiments.

## Short local results

All cases used 24 concurrent saves, 50-field snapshots, eight seconds of measured
load after warming, and a separate-process HTTP client. Current and the final
combination each ran twice; the intermediate variants ran once as a quick screen.
Throughput pools requests and duration across repetitions; p95 is the mean of
the individual run p95 values. Percent gains use this experiment's current-path
baseline, rather than results from an earlier run.

| Write path | Saves/second | Throughput change | HTTP p95 ms | API CPU ms/save |
| --- | ---: | ---: | ---: | ---: |
| Current | 376.2 | baseline | 119.9 | 2.66 |
| Reusable ORM statement | 411.1 | +9.3% | 98.0 | 2.43 |
| Reusable Core statement via connection | 433.6 | +15.3% | 94.3 | 2.30 |
| Fixed bound driver SQL | 447.4 | +18.9% | 85.6 | 2.23 |
| Fixed bound driver SQL + single-query probe | 456.0 | +21.2% | 69.4 | 2.19 |

The current-path repetitions produced 370.7/381.7 saves/second; the combination
produced 459.7/452.4. These are small local screens, not production capacity
estimates or a measurement of the maximum sustainable concurrency.

## What each experiment changes

`tests/latency_sql_templates.py` selects the following alternatives through
`FLOWFORM_LATENCY_UPSERT`:

- `current`: original repository, builds an ORM upsert each time.
- `reusable`: previously measured parameterized ORM upsert through the session.
- `core`: parameterized table-based upsert through the session's connection,
  avoiding ORM statement execution while retaining the session's transaction.
- `driver`: fixed SQL through `AsyncConnection.exec_driver_sql`, with separate
  positional parameters and explicit PostgreSQL type casts. This skips statement
  construction and SQLAlchemy compilation for the write. It is specific to
  PostgreSQL/asyncpg and duplicates the table/column names in SQL.

`FLOWFORM_LATENCY_SINGLE_QUERY_PING=1` uses the existing test-only asyncpg probe.
Health checks remain enabled, but the probe uses an autocommit SELECT instead of
an explicit BEGIN/probe/ROLLBACK. Writes still use durable transactions. This
patches dialect behavior and needs version-specific care before production use.

All versions perform the same single conditional upsert. None changes JWT
verification, snapshot validation, encryption, revision/protocol checks or commit
durability. Database statement compilation caching already exists in the current
stack; reusable SQL is not the introduction of the first SQL cache.

## Checks and limits

All 23,731 measured saves returned success. The HTTP harness verifies encrypted
snapshot persistence, rejects stale retries and checks one response write/commit
with no core SQL or KMS calls on save. Each SQL alternative passed PostgreSQL
checks for insertion, equal/older revision rejection, protocol mismatch rejection,
newer revision replacement, persisted bytes and rollback. The probe's dead-backend
reconnect and transaction tests passed in both combined runs. The seven benchmark
invocations completed with 29 passing tests in total, with optional tests skipped
when their experiment was disabled.

One Uvicorn worker, local Docker PostgreSQL, asyncpg and the existing SQLAlchemy
pool settings; no driver/pool-size changes, disabled GC or disabled durability.
The API used approximately one CPU core at this load. CPU counters cover the API
process, excluding the load client and PostgreSQL. Auth0 and KMS use the existing
local substitutes; real encryption, validation and commits run. Production network,
telemetry, provider costs and other endpoints are outside this screen.

## Run an individual experiment

```sh
FLOWFORM_RUN_SUBMISSION_LATENCY=1 \
FLOWFORM_LATENCY_UPSERT=driver \
FLOWFORM_LATENCY_SINGLE_QUERY_PING=1 \
FLOWFORM_LATENCY_SAMPLES=1 \
FLOWFORM_LATENCY_SEPARATE_LOAD=1 \
FLOWFORM_LATENCY_LOAD_CLIENT=tests/latency_speedups_client.py \
FLOWFORM_LATENCY_REPORT=.artifacts/snapshot-speedup.json \
uv run pytest -q -s tests/test_submission_latency.py
```

Set `FLOWFORM_LATENCY_UPSERT` to another path and omit
`FLOWFORM_LATENCY_SINGLE_QUERY_PING` to isolate the write implementation. The new
client defaults to eight seconds at concurrency 24; override with
`FLOWFORM_LATENCY_LOAD_SECONDS` and `FLOWFORM_LATENCY_LOAD_LEVELS` (comma-separated).
Avoid inheriting unrelated `FLOWFORM_LATENCY_*` experiment flags for comparisons.

The local matrix runner is `.artifacts/run_snapshot_speedups.py`. Raw comparison:
`.artifacts/snapshot-speedups-comparison.json`; individual reports and pytest logs:
`.artifacts/speedups-*.json` and `.artifacts/speedups-*.log`. Generated files under
`.artifacts` are ignored by Git.
