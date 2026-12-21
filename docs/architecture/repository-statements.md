# Repository statements: explicit preconstruction

**Define above. Construct once. Bind at execution.**

A repository function executes a SQL statement built once, when its module is
imported. It does not build one per call. Building a SQLAlchemy expression is
Python work: objects, allocations, garbage collection. A statement's shape does
not change between requests, so that work belongs to import time. SQLAlchemy's
compilation cache and the driver's prepared statements stay as they are; this
convention only removes the work in front of them.

```python
_GET_ENTRY = (
    ENTRY.add_columns(SurveyLink, ProjectSubject.user_id.label("assigned_user_id"))
    .join(SurveyLink, SurveyLink.survey_id == Survey.id)
    .outerjoin(ProjectSubject, ProjectSubject.id == SurveyLink.assigned_subject_id)
    .where(SurveyLink.id == bindparam("link_id"))
)


async def get_entry(session: AsyncSession, link_id: SurveyLinkId) -> Row | None:
    return (await session.execute(_GET_ENTRY, {"link_id": link_id})).one_or_none()
```

## The convention

- **Above its function.** Each statement sits directly above the function that
  runs it. Its name is the function's name in capitals with a leading
  underscore: `get_entry` runs `_GET_ENTRY`. A function that runs two
  statements names each after what it does (`mark_completed` runs
  `_COMPLETE_LINK` and `_COMPLETE_SESSION`). There are no statement modules or
  registries.
- **Complete.** Joins, predicates, loader options, locks, `RETURNING`, conflict
  clauses, ordering, limit and offset (`bindparam("limit", type_=Integer)`) and
  execution options are all part of the module-level statement. A per-call
  `.where()`, `.values()` or `.options()` on it means it was only partly built.
- **Values are parameters.** Each runtime value is a named `bindparam()`. The
  call passes a new dict of values: `session.execute(_STATEMENT, {...})`. Never
  call `.params()` per call, and never format values into SQL.
- **Shared pieces.** An expression several statements use, such as a scope
  tuple, a column list or a subquery, may sit at module level once (`LIVE`,
  `SCOPE`, `MEMBERS`, `PLATFORM_STORE`).
- **Builders run at import.** A statement that needs several steps, such as an
  upsert whose conflict clause names `excluded` or a chain of CTEs, is built by
  a function that only module-level code calls: `_SAVE_SNAPSHOT =
  save_snapshot_statement()`.
- **A few shapes: build each.** When the statement's shape depends on a few
  flags, build every shape and choose one with ordinary control flow:
  `_CREATE_SESSION[linked, assigned, authenticated]`,
  `_EXPORT_BATCH[selected, after]`, `_GET_MATERIAL` or `_LOCK_MATERIAL`. Do not
  merge structurally different queries into one with optional `OR` predicates.
- **Collections.** A variable-length `IN` uses
  `bindparam("ids", expanding=True)`, and the call passes a list.
- **Only expressions are shared.** Sessions, connections, results and
  parameter dicts are never module-level. Results are not cached.

## SQLAlchemy behaviour the convention depends on

Each item below was confirmed on SQLAlchemy 2.1.9.

1. **INSERT and UPDATE reserve their table's column names.** When a statement
   runs, its parameter names are compiled as column keys. In an `INSERT` or
   `UPDATE`, a parameter named after a column of the written table is taken as
   that column's value. A `WHERE` parameter with such a name raises
   `CompileError`. So a predicate parameter in an `UPDATE` uses another name:
   `where_project_id` (`SurveyLink.project_id == bindparam("where_project_id")`)
   or a descriptive one (`verified_email`). A value parameter may share its
   column's name (`.values(email=bindparam("email"))`).
2. **ORM synchronisation cannot see execution parameters.** An ORM `update()`
   or `delete()` synchronises objects already in the session. With the default
   `synchronize_session="auto"`, it evaluates the `WHERE` clause in Python using
   each placeholder's construction value, which is `None`. That never matches,
   and it still costs time on every call. `"fetch"` would match the right rows,
   but would then write `None` into them for each `SET` placeholder. So ORM
   `UPDATE` and `DELETE` statements set `synchronize_session=False`. A function
   that needs the changed row returns it with `RETURNING`, adding
   `populate_existing=True` for an entity. No current flow reads a synchronised
   object after its update.
3. **An ORM INSERT with parameters is a bulk INSERT.**
   `session.execute(insert(Entity)..., {...})` takes SQLAlchemy's ORM bulk
   INSERT path even for a single dict. Entity `INSERT` statements set
   `execution_options(dml_strategy="orm")`, the path they took before they had
   parameters.
4. **Some expressions have no SQL type.** `func.lower()` has no type of its own,
   so a parameter compared with it names one:
   `bindparam("email", type_=String)`. A placeholder in a select list does the
   same: `bindparam("role_id", type_=BigInteger)`.

## Dynamic statements

Most statements have a fixed shape. The ones below do not, and they suppress
FlowCheck's FF-N-002 with the reason:

| Functions | Why the shape varies | What is preconstructed |
| --- | --- | --- |
| `update_link`, `update_survey`, `update_subject`, `update_participant`, `update_member`, `update_project`, `update_project_role`, `update_survey_role` | A partial update sets only the columns the request gives. | `WHERE`, `RETURNING` and options; `.values(columns)` is added per call |
| `list_subjects`, `count_subjects` | Three independent filters make 18 shapes. | The statement and each condition; the conditions in use are added with one `.where()` |

Outside the repositories, `seed_permissions` builds a multi-row insert once at
startup, and the health check runs `text("SELECT 1")`. Neither runs per
request on a hot path, so both are left as they are.

## Enforcement

- FlowCheck **FF-N-002** reports SQLAlchemy construction in code that runs per
  call. That code is each repository coroutine and the module functions it
  reaches, including calls into a statement-building function in another app
  module. A function only module-level code calls is a builder, and is not
  reported.
- `tests/test_preconstructed_statements.py` compiles every module-level
  statement for PostgreSQL with the parameter names it is executed with, which
  catches item 1 without a database. It runs every conditional shape
  concurrently with different values and checks that each call passes its own
  parameters and that no statement changes. With `FLOWFORM_TEST_POSTGRES_URL`
  set, it also runs concurrent, repeated, empty and nullable response-store
  operations against PostgreSQL.

## Measured effect

`scripts/profile-api.sh run --profiler none --allocations`, 48 clients for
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
