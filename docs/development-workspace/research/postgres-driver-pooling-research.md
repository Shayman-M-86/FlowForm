---
title: "PostgreSQL driver and pooling research, 8 December 2026"
aliases:
  - "PostgreSQL driver and pooling research, 8 December 2026"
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

# PostgreSQL driver and pooling research, 8 December 2026

> Historical measurements. Commands and results describe the recorded checkout. See [current performance tooling](../../project-knowledge/backend/implementation/api-performance.md).

> **Historical.** Measured with the respondent latency harness, retired on
> 10 December 2026 (see git history for `tests/test_submission_latency.py`).
> The findings stand; the commands below no longer run. Current latency
> testing: [API latency](../../project-knowledge/backend/implementation/api-latency.md).

Changing connection checks and read-transaction behavior helped more than
replacing the pool. Psycopg 3 with SQLAlchemy's existing pool is a credible
supported candidate, especially with autocommit for the single read-only resolve
query. Its native pool did not improve this workload. The current asyncpg driver
can achieve similar timings with an experimental cheaper health probe, but that
requires a dialect customization rather than ordinary pool configuration.

These are research/benchmark changes only. Production drivers, dependencies,
pool settings, health checks and write transaction semantics remain unchanged.

## What was compared

The same real HTTP/PostgreSQL benchmark ran 14 configurations, plus repeats of
the default asyncpg, no-ping asyncpg and default Psycopg cases. Each had 50 fields,
six unrecorded warmups, 40 recorded requests per entry scenario and 320 samples
each for snapshot insertion/replacement. It exercised all three link types,
account verification, public/link starts, signed credentials, encrypted snapshots
and committed-data recovery. Equal-revision writes still had to return 409.

Runtime: Python 3.14.10, SQLAlchemy 2.1.9, asyncpg 0.32.0, Psycopg 3.3.9 with its
binary implementation, psycopg_pool 3.3.3 and PostgreSQL 17.10. Optional driver
packages were supplied through `uv run --with`; no dependency manifest or lock
file was changed. Setup and independent persistence verification always used
asyncpg; only the API's engines switched drivers.

Profiling was off, GC remained enabled, and transactions retained durable
PostgreSQL commits. The response connection retained 30-second statement and
10-second lock timeouts, translated to Psycopg's connection options. KMS and
Auth0 remained substituted. No TLS, remote database, WAN or external pooler was
involved.

## Sequential HTTP results

Medians in milliseconds. Resolve means the general link without a recognition
cookie; start means a new public browser; save means a new snapshot row.

| Driver / strategy | Resolve | Start | Save |
| --- | ---: | ---: | ---: |
| asyncpg, current SQLAlchemy pool + pre-ping | 3.33 | 7.63 | 5.20 |
| asyncpg, same pool without pre-ping | 2.65 | 6.82 | 4.49 |
| asyncpg, retained pool 15, overflow 0, FIFO, pre-ping | 3.44 | 7.87 | 5.20 |
| asyncpg, retained pool 15, overflow 0, LIFO, pre-ping | 3.45 | 7.67 | 5.25 |
| Psycopg, SQLAlchemy pool + pre-ping | 3.37 | 7.43 | 4.85 |
| Psycopg, SQLAlchemy pool without pre-ping | 3.08 | 7.30 | 4.50 |
| Psycopg native pool + checkout check | 3.45 | 7.61 | 4.90 |
| Psycopg native pool without checkout check | 3.16 | 7.10 | 4.53 |
| Psycopg, SQLAlchemy pool, prepare threshold 0, pre-ping | 4.17 | 7.77 | 5.09 |
| asyncpg, resolve-only autocommit, ordinary pre-ping | 3.10 | 7.67 | 5.14 |
| asyncpg, resolve-only autocommit, no pre-ping | 2.20 | 6.97 | 4.58 |
| Psycopg, resolve-only autocommit, ordinary pre-ping | 2.58 | 7.51 | 4.82 |
| asyncpg, experimental single-query pre-ping | 3.02 | 7.32 | 4.78 |
| asyncpg, experimental pre-ping + resolve-only autocommit | 2.54 | 7.24 | 4.78 |

Default asyncpg repeated at 3.43 / 7.61 / 5.14 ms; no-ping asyncpg at
2.77 / 6.89 / 4.44 ms; default Psycopg at 3.50 / 7.47 / 4.79 ms. Small differences
should be treated as local/run-dependent. The health-check saving and the roughly
7% Psycopg snapshot-save improvement were consistent across these repeats.

### Interpretation

- **Driver alone:** Psycopg improved snapshot insertion modestly and had a small
  start difference, while resolution was approximately unchanged. It was not an
  across-the-board faster replacement.
- **Health policy:** disabling per-checkout health checks saved approximately
  0.7–0.8 ms with asyncpg. It changes stale-connection behavior: a failed operation
  can discover a dead connection instead of a preliminary probe doing so.
  SQLAlchemy documents this as the difference between pessimistic and optimistic
  disconnect handling. [SQLAlchemy pooling](https://docs.sqlalchemy.org/en/21/core/pooling.html#disconnect-handling-optimistic)
- **Read transaction:** resolution is currently exactly one read-only SELECT.
  The test-only wrapper sets that connection to DBAPI autocommit before querying,
  and SQLAlchemy restores its isolation setting when it returns to the pool.
  Start, verification and save retain their transactions. This uses the documented
  [autocommit connection option](https://docs.sqlalchemy.org/en/21/core/connections.html#setting-isolation-level-or-dbapi-autocommit-for-a-connection).
- **Supported checked combination:** Psycopg plus resolve-only autocommit took
  2.58 ms for resolution and 4.82 ms for saving, about 23% and 7% below the original
  asyncpg baseline. This was achieved with ordinary driver/connection APIs and
  health checks still enabled.
- **Native pool:** the official integration uses `AsyncConnectionPool`,
  `close_returns=True`, `NullPool` and `async_creator=pool.getconn`. The experiment
  followed that pattern and opened/closed the pool with application lifespan.
  It used min 1 / max 15 connections. A native `check_connection` callback supplied
  the checked variant; SQLAlchemy's NullPool treats each lease as fresh, so its
  usual pre-ping is not an equivalent checkout check in this setup. The extra
  lifecycle machinery did not improve these measurements.
  [Psycopg integration](https://www.psycopg.org/psycopg3/docs/advanced/pool.html#integration-with-sqlalchemy),
  [SQLAlchemy integration](https://docs.sqlalchemy.org/en/21/dialects/postgresql.html#using-psycopg-connection-pooling)
- **Prepared statements:** forcing preparation from first use was slower for
  resolution. Installed Psycopg source clears its prepared-statement manager
  after a transaction rollback; our ordinary read session ends with rollback.
  That is a plausible contributor, not an isolated causal measurement. Do not
  assume that preparing every statement improves this access pattern.
  [Preparation controls](https://www.psycopg.org/psycopg3/docs/api/connections.html#psycopg.Connection.prepare_threshold),
  [Psycopg 3.3.9 rollback implementation](https://github.com/psycopg/psycopg/blob/3.3.9/psycopg/psycopg/_connection_base.py)

## An experimental checked asyncpg alternative

The installed asyncpg dialect's default probe enters a transaction, probes and
rolls back. The benchmark also tested temporarily setting the DBAPI adapter to
autocommit, executing `SELECT 1`, and restoring the previous setting in `finally`.
SQLAlchemy's surrounding pre-ping disconnect handling stays in place.

This yielded 3.02 / 7.32 / 4.78 ms, or 2.54 / 7.24 / 4.78 ms when combined with
resolve-only autocommit. It kept health checks and required no driver migration.

The opt-in integration check terminated this test engine's idle PostgreSQL
backend, verified automatic reconnection on checkout, and confirmed that writes
still rolled back before and after reconnection. Both runs passed. The regular
API benchmark also passed consumption, binding and encrypted persistence checks.

This remains a version-specific dialect prototype in `tests/latency_pooling.py`.
It has not been tested through PgBouncer, under network partitions or against all
driver cancellation/failure modes. The existing transaction-based probe was added
for a real PgBouncer compatibility issue, so replacing it globally needs more
than a happy-path speed result. It is not installed in production code.
[SQLAlchemy issue 10226](https://github.com/sqlalchemy/sqlalchemy/issues/10226)

## Concurrent pooling observations

Each configuration additionally ran 8 and 32 simultaneous HTTP workers for
resolve and save, with eight measured requests per worker after three warm rounds.
Each save worker had its own submission credential and increasing revisions.
The maximum database connection budget was 15 per bind in all compared pools;
the standard pool retained 5 with 10 overflow slots, while fixed variants retained
15 with no overflow. Native pools could grow from 1 to 15.

At 32 workers, the original asyncpg pool recorded approximately 176 resolve and
174 save requests/second. Fixed FIFO/LIFO cases were around 170–175 / 172–173;
checked Psycopg native pooling around 168 / 176. No new physical connections were
created during those timed 32-worker windows, after warmup. Larger retained pools
and LIFO did not demonstrate a throughput gain in this workload.

These are closed-loop comparisons with client, server and pytest in one process
sharing the GIL, including GC pauses. They are **not production capacity figures**
or a complete pool-contention study. They do not justify increasing production
connection limits. SQLAlchemy's LIFO option affects which idle connection gets
reused, rather than reducing the number of operations in a transaction.
[FIFO/LIFO behavior](https://docs.sqlalchemy.org/en/21/core/pooling.html#using-fifo-vs-lifo)

## Other researched approaches

**PgBouncer:** worth evaluating for sharing a finite set of PostgreSQL backends
across many application workers. Transaction pooling releases a backend after
each transaction. It also has its own delayed server health checks. This can
change connection capacity and churn, but it was not benchmarked here and does
not imply lower latency for an already warm local connection. Modern protocol
prepared-statement support requires appropriate configuration; statement pooling
does not support our multi-statement starts/verification transactions.
[Pooling modes](https://www.pgbouncer.org/features.html),
[server checking](https://www.pgbouncer.org/config.html#server_check_delay),
[prepared-statement configuration](https://www.pgbouncer.org/config.html#max_prepared_statements)

**Psycopg pipeline mode:** useful when independent commands can be sent before
waiting for results, especially over higher-latency networks. Most start steps
depend on earlier results, and save already writes through one upsert. It is a
candidate for a separate batching investigation, not a pool setting that
automatically combines the current awaited calls. Not benchmarked here.
[Pipeline documentation](https://www.psycopg.org/psycopg3/docs/advanced/pipeline.html)

**Raw asyncpg or PSQLPy:** these expose their own pools and SQL APIs. Replacing
AsyncSession/ORM calls with them is a data-access change, rather than a pool toggle.
It might remove Python query/ORM construction on a narrowly selected hot path,
but this investigation did not establish an end-to-end gain from such a rewrite.
[asyncpg pools](https://magicstack.github.io/asyncpg/current/api/index.html#connection-pools),
[PSQLPy API example](https://github.com/psqlpy-python/psqlpy#usage)

## Adoption considerations in this repository

A Psycopg migration is feasible, but changing a URL alone is insufficient:

- `app/core/settings.py` currently accepts only asyncpg and aiosqlite schemes.
- `app/database/config.py` supplies response timeout arguments in asyncpg's format.
- `app/capabilities/respondents/repository.py` and several feature repositories
  translate asyncpg exception classes. Equivalent constraint/error behavior needs
  driver-independent SQLSTATE/constraint handling and negative/concurrency tests.
- Pool lifecycles and total connections must be budgeted across workers and both
  database binds. Current defaults can allow up to 30 connections per worker.

The benchmark overrides the engine factory and lifespan only in tests. Existing
settings validation and production exception translation were not weakened.
Positive HTTP/persistence results do not certify a complete driver migration.

## Reproduction and artifacts

```bash
FLOWFORM_RUN_SUBMISSION_LATENCY=1 \
FLOWFORM_LATENCY_DRIVER=psycopg \
FLOWFORM_LATENCY_READ_AUTOCOMMIT=1 \
FLOWFORM_LATENCY_SAMPLES=40 \
FLOWFORM_LATENCY_WARMUP=6 \
FLOWFORM_LATENCY_CONCURRENCY=8,32 \
FLOWFORM_LATENCY_REPORT=.artifacts/driver-psycopg-read-autocommit.json \
uv run --with 'psycopg[binary,pool]==3.3.9' --with 'psycopg-pool==3.3.3' \
pytest -q -s --disable-warnings tests/test_submission_latency.py
```

Additional test controls: `FLOWFORM_LATENCY_POOL=psycopg` selects the native pool;
`POOL_PRE_PING=0` disables checkout checks; `POOL_SIZE`, `MAX_OVERFLOW` and
`POOL_LIFO=1` select SQLAlchemy pool strategies; `PREPARE_THRESHOLD=0` controls
Psycopg preparation. All require the `FLOWFORM_LATENCY_` prefix.
`FLOWFORM_LATENCY_SINGLE_QUERY_PING=1` enables the asyncpg prototype and its
reconnection/rollback integration test. Per-request detailed profiling cannot
be combined with concurrent load.

Ignored artifacts include `driver-pool-matrix.json`,
`driver-pool-matrix-followup.json`, all `driver-*.json` raw reports and logs,
and the matrix runner `.artifacts/run_driver_matrix.py`.
