---
title: "Repository statements: explicit preconstruction"
aliases: ["Repository statements: explicit preconstruction"]
document_type: implementation
status: draft
authority: canonical
verified_evidence_digest: null
last_edited: 2026-12-30
tags: [backend]
related_code: ["../../../../backend/tests/test_preconstructed_statements.py"]
change_triggers: []
related_docs: ["Backend implementation documentation"]
---

# Repository statements: explicit preconstruction

**Define above. Construct once. Bind at execution.**

## Native PostgreSQL repositories

Use a module-level SQL string and positional asyncpg parameters for all
repository queries. Litestar supplies `core_conn` or `response_conn` to a route. The
service owns `async with conn.transaction()` and passes the same connection
to each repository call in that transaction. The permission guard borrows
a core connection only on a cache miss or when a fresh grant is required.

Snapshot saves acquire a response connection after verification, validation and
encryption. PostgreSQL commits the single conditional upsert implicitly. Only
this fixed statement opts into `acquire(stateless=True)`. On successful return
with no transaction open, asyncpg skips the server reset query. Keep the
default reset if adding any session state, such as settings or listeners.

```python
_GET_PROJECT = _PROJECTS + " AND p.id = $2"


async def get_project(conn: Connection, user_id: UserId, project_id: ProjectId) -> ProjectResponse | None:
    row = await conn.fetchrow(_GET_PROJECT, user_id, project_id)
    return None if row is None else ProjectResponse(**row)
```

Combine only fixed SQL fragments. Bind every runtime value separately.
Use `fetch` for lists, `fetchrow` for a single row, `fetchval` for a scalar
and `execute` for writes without a result. Ensure the query guarantees
cardinality because `fetchrow` returns the first match. Use column aliases
to match DTO fields. Preserve the difference between an omitted field and
an explicit null. Map known constraint names through `constraint_errors`.

Each worker opens separate asyncpg pools for core and response data on
demand, up to 15 connections per pool in addition to SQLAlchemy capacity.
All feature repositories and the submission cleanup worker use native
connections. SQLAlchemy still supports schema definitions, migrations and
health checks. Keep each transaction on one driver. For cross-database
deletion, recover the locator first. Delete the core row inside a transaction
and erase the response only if the delete won. Commit the response transaction
first. An erasure failure rolls back the core deletion so recovery can retry.

## Concurrent writes

Use conditional writes and unique constraints instead of explicit locking reads.
A draft save checks its revision and status. Publication also compares the
previous publication ID. A competing creation retries version allocation up to
eight attempts. Role edits use serializable transactions with up to three
attempts to keep concurrent permission replacements separate. Exhausted
attempts return a conflict.

A session completion updates only an in-progress session. Only that update
can increment the link count. Concurrent retries read the winning result.
PostgreSQL still coordinates conflicting writes and foreign keys internally.

Use named projections for typed records. Read survey documents as JSON text
for delivery and export. Parse them when copying or compiling a draft.
Translate only known database constraints and propagate unexpected errors.

## Verification

`tests/test_preconstructed_statements.py` checks native query use and
concurrent parameter isolation. With `FLOWFORM_TEST_POSTGRES_URL` set to a
disposable database, it prepares repository statements against PostgreSQL
and exercises concurrent response writes. The fixtures recreate tables.

## Historical SQLAlchemy preconstruction benchmark

`just profile-api run --profiler none --allocations`, 48 clients for
15 s per scenario, two baseline runs alternated with two runs of this change
on the same machine (2026-12-21). Each figure is the mean of four unprofiled
samples (before and after the allocation pass, in both runs). The tracked
migrations had been removed, so for this comparison only, both trees loaded
`schema/core.sql` and `schema/response.sql` in place of `alembic upgrade head`.

| Scenario | Before (req/s) | After (req/s) | Change | p95 before → after |
| --- | ---: | ---: | ---: | --- |
| resolve | 977 | 1,161 | +19% | 58 → 51 ms |
| start | 629 | 905 | +44% | 95 → 67 ms |
| save | 868 | 990 | +14% | 79 → 69 ms |
| journey | 706 | 889 | +26% | 101 → 82 ms |

In every scenario, the lowest of the four samples with the change was higher
than the highest of the four without it. No request failed in any run.
