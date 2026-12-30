---
title: "Reusable snapshot SQL benchmark, 8 December 2026"
aliases:
  - "Reusable snapshot SQL benchmark, 8 December 2026"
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

# Reusable snapshot SQL benchmark, 8 December 2026

> Historical measurements. Commands and results describe the recorded checkout. See [current performance tooling](../../project-knowledge/backend/implementation/api-performance.md).

> **Historical.** Measured with the respondent latency harness, retired on
> 10 December 2026 (see git history for `tests/test_submission_latency.py`).
> The findings stand; the commands below no longer run. Current latency
> testing: [API latency](../../project-knowledge/backend/implementation/api-latency.md).

A reusable parameterized SQLAlchemy upsert improved snapshot-save throughput by
6.7% at 24 concurrent requests in this local experiment. This is a modest saving,
not evidence of a large throughput multiplier.

Only the upsert statement construction changed. The candidate lives in
`tests/latency_sql_templates.py` and is enabled by
`FLOWFORM_LATENCY_SQL_TEMPLATE=1`; the production repository is unchanged.
Both versions use the same ORM insert target, conflict condition and RETURNING.
Database round trips, encryption, validation, models, driver and pool settings
are identical.

## Results

Each version ran twice, in current/template/template/current order. Each run
measured 10 seconds at each concurrency after warming the connections, using
independent submissions per worker and 50-field answer payloads. Throughput is
pooled across the two runs; latency columns are averages of their respective
per-run percentiles, not percentiles of combined samples.

| Concurrent saves | Version | Saves/second | p50 HTTP ms | p95 HTTP ms | API CPU ms/save |
| ---: | --- | ---: | ---: | ---: | ---: |
| 1 | Current | 191.5 | 5.16 | 5.61 | 2.67 |
| 1 | Reusable | 196.1 | 5.05 | 5.42 | 2.56 |
| 24 | Current | 382.1 | 56.30 | 126.10 | 2.62 |
| 24 | Reusable | 407.6 | 53.06 | 97.82 | 2.45 |

At 24 concurrent saves, throughput increased 6.7%, API CPU per save fell 6.3%,
and average run p95 fell 22.4%. The individual throughput results were
381.2/383.0 saves/second for current and 407.4/407.8 for reusable. At concurrency
one, throughput improved 2.4%.

All 23,592 measured HTTP saves succeeded. PostgreSQL contract tests passed for
both implementations: insert, equal/older revision rejection, protocol mismatch
rejection, newer revision update and final persisted bytes. The A/B runs finished
with eight passing tests in total; optional ping checks were skipped.

## Limits and reproduction

One Uvicorn worker, loopback HTTP, Docker PostgreSQL, current asyncpg and
SQLAlchemy pooling with pre-ping enabled. GC remained enabled. Real snapshot
encryption and database commits ran; Auth0 and KMS used the existing local test
substitutes. The load client ran in a separate process. API CPU comes from the
server process's Linux CPU counters and excludes PostgreSQL and the load client.
At concurrency 24, API CPU was approximately one full core in both versions.
Two short repetitions show a consistent local difference, not a production
capacity guarantee or a new concurrency threshold.

The local runner is `.artifacts/run_upsert_ab.py`; run it with
`uv run python .artifacts/run_upsert_ab.py`. It invokes the opt-in Docker HTTP
benchmark with `.artifacts/upsert_ab_client.py` as the load client and clears
other latency experiment settings. Raw results are in
`.artifacts/upsert-ab-comparison.json` and `.artifacts/upsert-*.json`; individual
pytest logs are `.artifacts/upsert-*.log`. These generated artifacts are ignored
by Git.
