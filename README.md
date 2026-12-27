# FlowForm API

FlowForm is a feature-based modular monolith built with Litestar and Python 3.15.

## Run locally

Install [uv](https://docs.astral.sh/uv/getting-started/installation/). Copy `.env.example` to `.env` and fill in the required settings, including a dedicated random signing secret of at least 32 bytes. Run from the repository root.

```sh
uv sync --locked
uv run --env-file .env uvicorn app.core.app:create_app --factory --reload --no-access-log
```

- [API documentation](http://127.0.0.1:8000/schema) and [OpenAPI JSON](http://127.0.0.1:8000/schema/openapi.json)
- [Liveness](http://127.0.0.1:8000/health/live) checks the API process.
- [Readiness](http://127.0.0.1:8000/health/ready) queries both databases and returns HTTP 503 if either check fails.

## FlowForm integration direction

Integration is based on FlowForm's `codex/reconcile-branches` branch. This
repository supplies the replacement backend and production contracts;
Test-suite supplies the portable document editor and respondent experience.
FlowForm owns the host application, styling, infrastructure and CI. Changes
from the old `feature` branch are not being imported, and branch cleanup is
deferred.

The frontend adapters must follow this API's document saves, numeric identities,
complete snapshots and current access rules. Test-suite's typed ULIDs and
per-answer demo revisions are not wire contracts. See
[frontend examples](examples/README.md),
[survey access and identity](docs/architecture/survey-access-and-identity.md)
and [integration entry points](docs/deployment/migration-adapters.md).
The backend is a fresh start; legacy database upgrades, old link compatibility
and session resume are outside the target. Repository import and deployment
have not been completed by documenting this direction.

## Migration adapters

The following entry points are intended to survive importing this repository as
FlowForm's `backend/` directory. Run scripts from any working directory.

```sh
bash scripts/export-openapi.sh                         # writes openapi.yaml
bash scripts/export-openapi.sh --check                 # fails on missing/stale output; never writes
bash scripts/export-openapi.sh --output /tmp/api.yaml  # alternate destination
python scripts/healthcheck.py                          # readiness on localhost:5000
bash scripts/start.sh                                  # ASGI server on port 5000, two workers
bash scripts/run-tests.sh --ai                         # compact application tests
bash scripts/run-checks.sh                             # lint, format, types, architecture, contracts, Auth0
bash scripts/run_backend_security.sh                   # locked dependency audit and Bandit
bash scripts/export-schema.sh core                     # writes schema/core.sql
bash scripts/export-schema.sh response                 # writes schema/response.sql
```

The exporter lives in `scripts/export_openapi.py`, alongside the other migration
and development tools; it is excluded from the runtime image. Run it through
the shell wrapper or `uv run python -m scripts.export_openapi` from the root.
It needs the development dependencies, but no `.env`, credentials,
database, running server, or external connections. It registers the actual
routers with schema-only dependency declarations and uses the same OpenAPI
configuration and route-documentation plugin as the running app. Tests compare
the full exported and runtime schemas. Permission-protected operations carry
`x-flowform-rbac: {permission: ...}`, as consumed by FlowForm's existing frontend
generator. Authentication and Problem Details documentation are retained.
The wrapper also accepts the leading `--` forwarded by pnpm. `.redocly.yaml`
preserves FlowForm's existing validation configuration.

The test wrapper passes pytest options through, including `-k` and explicit test
paths; `--ai` selects compact output and `--verbose` selects verbose output.
Pytest's configured default runs application tests, not FlowCheck's own suite.
It does not create or rebuild Docker services. Legacy Docker-only flags fail
with an explanation. PostgreSQL tests still require an explicitly configured
disposable `FLOWFORM_TEST_POSTGRES_URL`; the latency benchmark remains opt-in.

Checks can also run individually, for example `bash scripts/run-checks.sh types
contracts`. All selected checks run before the script returns a combined failure
status. Application typing covers `app`, `tests` and `scripts`; FlowCheck package
fixtures are checked separately. Architecture checks report regressions against
HEAD through `flowcheck diff`.

The schema exporter compiles PostgreSQL DDL from the registered ORM metadata
without a connection or application settings. Both database snapshots are
checked by the `contracts` gate. It supports `--output` and read-only `--check`.
FlowForm's SQL bootstrap can consume these in place of its old schema files,
keeping its role creation, schema ownership, search paths and grants. The core
snapshot includes deferred foreign keys after table creation. Apply these only
to fresh databases: they are not Alembic upgrade revisions and do not convert
existing data. Permission seeding remains a separate command.

The security wrapper uses the locked `security` dependency group and retains
FlowForm's High-severity/High-confidence Bandit thresholds. It audits public
dependencies from all groups, including the workspace's dependencies. The local
FlowCheck project and native cache wheel are excluded from public package lookup;
the audit does not assess their own source or native code. Temporary audit input
is removed on exit, and scans never create a repository `requirements.txt`.

Build the runtime with `docker build -t flowform-api .`. After importing it as
`backend/`, use `docker build -f backend/Dockerfile -t flowform-api backend`.
The image installs the checked-in Python 3.15/Linux x86-64 cache wheel and
production dependencies, without Rust or developer tools. `HOST`, `PORT`, and `WEB_CONCURRENCY` configure the
launch script; extra arguments are passed to Uvicorn. Changing `PORT` also
requires overriding the health probe's `--url`.

Supply deployment settings through environment variables and `/run/secrets`.
The Rust public-key cache uses System V shared memory, including with
`--read-only`; workers in this container share its IPC namespace. No cache
directory is required. Do not bake `.env` or secrets into the image.
The probe accepts `--url` and `--timeout`, and returns 0 only for HTTP 200.
The image performs no schema migrations or permission seeding on startup.

Generic PostgreSQL/TLS, versioned PostgreSQL baselines, operational validation and signing
tools, structured logging, Auth0 packaging, cleanup scheduling templates and
frontend contract fixtures are prepared here. See the [deployment adapter guide](docs/deployment/migration-adapters.md)
for commands, configuration and the remaining destination-repository work. Browser tracing
headers (`traceparent`, `tracestate`, `baggage`) are allowed by CORS alongside
the permission-token header.

Settings use the variable names the deployment already sets: a name splits on its first two underscores into prefix, group and field, so `FLOWFORM_AUTH0_MGMT_ID` is `settings.flowform.auth0.mgmt_id` and `DATABASE_CORE_APP_USER` is `settings.database.core.app_user` (see `app/core/settings.py`). Both databases are required. The example environment selects separate local SQLite files with `DATABASE_CORE_URL` and `DATABASE_RESPONSE_URL`; for PostgreSQL, set either a `postgresql+asyncpg://` URL or `DATABASE_*_HOST`, `_NAME`, `_APP_USER` and `_APP_PASSWORD` (`_PORT` defaults to 5432; use `DATABASE_*_SSL_MODE=verify-full` for verified TLS). Secrets may also be Docker secret files in `/run/secrets` named after their variable. Environment variables override `.env`, which overrides secret files. `FLOWFORM_LOGGING_LEVEL` controls application logging and defaults to `INFO`.

## Architecture

The proposed [encryption, linkage, and submission authorisation architecture](docs/architecture/encryption-architecture-idea/README.md)
has a high-level introduction and linked technical sections. It is an exploratory
design, separate from the implemented application described below.

| Package | Responsibility |
| --- | --- |
| `app/api` | App composition, HTTP error mapping, and request execution |
| `app/api/middleware`, `app/api/guards` | Authentication middleware, the permission token response hook, and route guards |
| `app/api/guards/permissions` | Permission guard, grant tokens, and the permission query |
| `app/features` | Feature-owned routes, contracts, services, queries, and errors |
| `app/core` | Settings and common application errors |
| `app/database` | Engine and session configuration and migrations |
| `app/models/orm` | SQLAlchemy bases and table mappings |
| `app/models/schema` | Shared `Literal` vocabularies (`enums.py`) used by the ORM and API layers |
| `app/workers` | Background, scheduled, and queue-driven workflows |
| `app/capabilities`, `app/repositories` | Reusable behavior and shared queries |
| `app/integrations` | External provider clients and application instrumentation |

The health feature shows the routing, dependency injection, and error mapping conventions. As new features need shared services, construct them at startup and inject the existing instances with Litestar providers scoped to their consumers. Pass request-specific state to service methods.

Keep request and response schemas in each feature's `schemas.py`. Features group related areas; one with several areas splits its routes, services and repositories into packages with one module per area. Routers use `path=""`, and each route carries its full path built from the module's `ROUTE` constant. Add `app/schemas` when a transport-independent schema is shared across features or workers.

FlowCheck enforces this structure from a declared definition,
[architecture.toml](packages/flowcheck/src/flowcheck/architecture.toml): the
files a feature may hold (`routes`, `service`, `repository`, `schemas`,
`errors`, `dependencies`), that only `app/api/routers.py` imports a feature's
routes, that a feature's schemas stay within it, and which layers may not
import which. Changing the structure is an edit there.

Use `core_session` and `response_session` as named Litestar dependencies. Advanced Alchemy manages request session cleanup. Features and worker workflows own their transactions, typically with `async with session.begin():`. Pass that session to repositories and use a separate session for each concurrent database task. Workers can open their own sessions with `config.get_session()` and own the engine lifecycle of their process.

## Projects

The projects feature currently exposes four user-only operations:

| Endpoint | Behavior |
| --- | --- |
| `POST /projects` | Creates a project, default response-store record, system Owner role, permission assignments, and creator membership in one core transaction; returns 201 |
| `GET /projects` | Lists projects where the user has active membership, newest first |
| `GET /projects/{project_id}` | Reads a project through active membership; returns 404 when it is not visible |
| `GET /projects/{project_id}/my-permissions` | Reads current project permissions, sorted by name; returns an empty list without an active grant |

Machine tokens are refused by `require_user`. An active membership can read its
project even without an assigned role. Permission inspection always reads the
database and returns `Cache-Control: no-store`; it does not use permission-token
caching. Project slugs are unique, and an existing slug returns 409.

Create the core schema separately, then seed the shared permission catalogue
explicitly before creating projects:

```sh
uv run --env-file .env python -m app.database.seed_permissions
```

The seeder is PostgreSQL-only and preserves existing permission rows. Project
creation rolls back if the catalogue is incomplete. No database setup or
seeding runs during application startup.

Each new project gets a default response-store record pointing at this
deployment's response database by its binding (`{"bind_key": "response"}`,
`PLATFORM_RESPONSE_STORE` in `app/database/config.py`), never by credentials.
Creating a project does not provision a physical database.

Project updates and deletion, roles, members, invitations, survey roles and
survey members live in `app/features/projects/`; subjects and participants in
`app/features/subjects/`. See the [codebase map](docs/architecture/codebase-map.md)
for every feature's layout.

## Errors

Application code raises an error that says what went wrong, and one table
decides how it is reported. Define errors next to the code that understands
them (a feature's or integration's `errors.py`) as a subclass of a category in
[app/core/errors.py](app/core/errors.py), with a `detail` that is safe for
clients to see:

```python
class SurveyNotFoundError(NotFoundError):
    detail = "The survey does not exist."
```

[app/api/errors.py](app/api/errors.py) maps the categories to responses, and
every response is RFC 9457 problem details (`application/problem+json`):

| Raised | Response |
| --- | --- |
| `NotFoundError` | 404 |
| `ConflictError` | 409 |
| `RejectedError` (a business rule refuses a well-formed request) | 422 |
| `UnavailableError` (a database or provider is down) | 503 |
| any other `ApplicationError` | 500 |
| Litestar's own: invalid input, authentication, guards, unknown routes | 400, 401, 403, 404/405 |
| anything else (a bug) | 500, with no internal detail |

Do not raise HTTP exceptions or bare built-ins from features: declare input
constraints in schemas and parameters instead, and let the authentication
middleware and guards reject requests. An exception's own message is for logs
only. Expected outcomes are not logged as failures; an unavailable dependency
logs a warning with its cause; anything reported as a 500 logs its traceback.
Every response's `title` is its status's standard phrase and `detail` explains
this occurrence; invalid input also lists each failure under `extra`.

OpenAPI documents these responses without any declaration on the routes:
[app/api/problems.py](app/api/problems.py) derives each operation's error
responses from the route itself (400 where it takes input, 413 where it takes a
body, 401 where it authenticates, 403 where it has guards) and documents every
other status under `default`, all as `application/problem+json`. The same
plugin ([app/api/openapi.py](app/api/openapi.py)) documents each operation's
security from the opts the authentication middleware reads: a bearer token is
required by default, optional with `optional_auth`, and absent with
`exclude_from_auth`.

## Database migrations

To measure the latency of the whole survey lifecycle (editing, publishing,
links, respondent resolution, sessions and saves, results and export) against
disposable Docker PostgreSQL, use the [API latency benchmark](docs/testing/api-latency.md).
For repeatable concurrent load, per-worker Tachyon profiles, allocation diagnostics
and offline reports, run `bash scripts/profile-api.sh run`; see the
[performance and profiling guide](docs/testing/api-performance.md).

Submission session/snapshot endpoints, signing and KMS configuration, response
recovery and retention are documented in
[the submission endpoint contract](docs/architecture/submission-endpoints.md).
The frozen wire format is [profile 1](docs/architecture/submission-profile-v1.md).

Use `CoreBase` for core tables and `ResponseBase` for response tables. Register new ORM modules in `app/models/orm/__init__.py` so Alembic autogeneration sees the mapped tables. The two databases have independent migration histories. Run migrations explicitly before starting an API version that requires them.

```sh
uv run alembic -n core upgrade head
uv run alembic -n response upgrade head
```

Generate a revision against the database whose models changed.

```sh
uv run alembic -n core revision --autogenerate -m "describe the core schema change"
```

## Checks

Each tool owns one job; the process and every tool's settings are declared in
`pyproject.toml`.

```sh
uv run ruff check .          # lint
uv run ruff format --check . # formatting
uv run pyrefly check         # type checking
uv run pytest                # the application's tests (seconds)
```

Besides conventional lint, Ruff's selection runs the security rules (`S`),
bans imports inside functions (`PLC0415`; a genuine exception needs
`# noqa: PLC0415` with its reason) and flags statements that do nothing
(`B018`).

Occasionally, run `uv run vulture` to look for unused code in `app/`. It is a
manual review aid, not a gate: what it should ignore (the schema mirror in
`app/models`, framework hooks) is declared under `[tool.vulture]`.

Architecture-aware analysis follows the ownership and lifecycle principles in
`Claude.md`. Install its optional dependency group and run from the repository root:

```sh
uv sync --locked --group flowcheck
uv run --group flowcheck flowcheck check
uv run --group flowcheck flowcheck diff --format json
uv run --group flowcheck flowcheck diff --base main
uv run --group flowcheck flowcheck graph --format json
uv run --group flowcheck flowcheck visualize     # interactive diagram: flowcheck-graph.html
uv run --group flowcheck flowcheck locality      # import distances, a measurement
uv run --group flowcheck flowcheck files         # metrics for every file: complexity, connections, findings
uv run --group flowcheck flowcheck flow app/api/errors.py:72  # where a line's values come from
uv run --group flowcheck flowcheck complexity    # a score per behaviour (route, startup, failure handling)
uv run --group flowcheck flowcheck hotspots      # every measurement side by side; flags spots high in many
uv run --group flowcheck flowcheck architecture  # declared structural rules and what they match
uv run --group flowcheck flowcheck rules         # every rule and where it applies
uv run --group flowcheck flowcheck contracts
uv run --group flowcheck pytest packages/flowcheck/tests  # FlowCheck's own suite (minutes; only when changing FlowCheck)
```

FlowCheck reports its own architectural and semantic rules plus an allowlist of
Ruff, Pyrefly and Pyright diagnostics mapped to root causes. See
[the flowcheck guide](packages/flowcheck/README.md) for rules, the declared
architecture, import locality, justified suppressions and `[tool.flowcheck]`
overrides (including per folder), diagnostic output, regression enforcement,
writing new rules, and the limits of static inference.

For editor underlines and Problems-panel entries, run **Tasks: Run Task →
Flowcheck: Check Workspace** in VS Code/Cursor after saving your files. A
manually triggered extension with detailed hovers and quick fixes (suppress a
finding with a justified comment) is also available; see the
[editor extension guide](packages/flowcheck-vscode/README.md) for installation.

## Authentication and authorization

Litestar integration and permission logic are separate.

| Module | Owns |
| --- | --- |
| `api/middleware/authentication.py` | Auth0 middleware that puts the verified subject on `request.user` |
| `api/guards/permissions/before_send.py` | The response hook that returns fresh permission tokens |
| `api/guards/permissions/guard.py` | `PermissionGuard`: the whole permission decision |
| `api/guards/permissions/tokens.py` | `Grant`, the single permission model, and `issue`/`read` for its signed token |
| `api/guards/permissions/repository.py` | `get_grant`, the database lookup |

Authentication uses the official [Auth0 API SDK](https://github.com/auth0/auth0-api-python). The lockfile currently selects its `1.0.0b11` beta release. The SDK handles OIDC discovery, JWKS caching, RS256 signature verification, and standard access-token claim validation. The SDK's `verify_request()` handles bearer-header parsing and token verification. FlowForm validates the subject and exposes it directly as a string.

Application construction lives in `app/core/app.py`, the composition root. `create_app()` reads top to bottom: it loads settings, constructs the shared HTTP client, the two database configs, telemetry and the permission and machine client guards in dependency order, then declares the Litestar app from them. The factory functions in `app/core/factory_functions.py` hold the configuration worth naming (`logging_config()`, `cors_config()`, `openapi_config()`), and `http_lifespan` there closes the HTTP client on shutdown. The SQLAlchemy plugin owns the database engines. Discovery and key retrieval happen on the first verification and are cached by the SDK. Provider outages return HTTP 503, and invalid access tokens return HTTP 401.

All database and authentication settings are required. Authentication applies to every route by default. Explicit public routes can declare `opt={"exclude_from_auth": True}`.

Each feature exports its own `Router` instance, including its URL prefix and tags. `app/api/routers.py` only collects those routers. Resource authorization uses the `require_permission` guard callable, which delegates to the startup-created `PermissionGuard` in application state. Routes declare what they need through `opt`:

```python
@get(
    "/{survey_id:int}",
    opt={"permission": PERMISSIONS.survey.view},
)
async def get_survey(project_id: DatabaseId, survey_id: DatabaseId) -> SurveyResponse: ...
```

For each request the guard reads the subject from `request.user`, the IDs from the path, the permission token from the `FlowForm-Permission-Token` header, and the permission from `opt`. The permission's name says what it applies to: a `project:` permission requires `{project_id:int}` in the path, and a `survey:` permission requires `{project_id:int}` and `{survey_id:int}`. A guarded route that does not declare `permission` fails with HTTP 500 rather than becoming public. `"fresh": True` forces a database lookup for sensitive operations. The authenticated subject string is available as `request.user`, verified access claims as the `request.auth` dictionary, and the `Grant` as `request.state.permission`.

The guard first tries the permission token. If it is missing, invalid, or bound to another user or resource, the guard opens a session from the core session factory and calls `repository.get_grant(session, subject, project_id, survey_id)`. That returns the user's complete `Grant` or `None` for denied access. The guard trusts that grant, so the query must return permissions for exactly the requested user, project, and survey, and must check that the survey belongs to the project. It is one query returning `(user_id, permission name)` rows: the permissions of the user's role in an active project membership, plus, for a survey, the permissions of their survey role on that survey. The survey must belong to the project.

After a successful lookup, a dedicated HS256 secret signs a permission token valid for five minutes. The token is bound to the authenticated user, project, optional survey, issuer, audience, and token purpose. Role changes can take up to five minutes to affect cached decisions. `tokens.py` only signs and verifies. The guard decides whether a verified grant applies to the request. Changing the permission secret invalidates existing permission tokens.

The database's `ck_survey_links_assignment` constraint permits only general
unassigned links and private/authenticated assigned links. The fresh bootstrap
DDL is generated from ORM metadata; no database upgrade is performed on startup.

The pre-change complexity snapshot and commit are in [`COMPLEXITY_BASELINE.md`](COMPLEXITY_BASELINE.md).

## Shared key cache

Every API worker in the same IPC namespace shares a Rust cache of survey encryption and linkage public keys, provided by [`flowform-cache`](packages/flowform-cache/README.md). Each entry is identified by the numeric survey ID and key version and holds both 1,216-byte profile-1 public keys. Rust owns shared memory, slot selection, TTL, eviction, integrity checks and process synchronization; Python only wires the dependency and retrieves database values on misses.

Workers attach during application startup. `FLOWFORM_CACHE_NAME` and `FLOWFORM_CACHE_CAPACITY` must match across workers; no directory setting is used. The default 1,000 slots use about 2.5 MB. The cache uses Linux System V shared memory and creates no files. Workers in separate containers must share an IPC namespace to share it.

`get(survey_id, key_version, expected_digest=...)` returns both public keys and the protocol version, or a miss. `insert(...)` returns the public-key fingerprint for the access token, even if contention prevents insertion. Signed fingerprints are checked in Rust; a miss reads the pinned key version from the database. Slot operations never wait for a lock, and collisions replace an existing entry. Expiry is lazy, with no cleanup worker or scan. A worker shutdown only detaches its view. Remove the shared name with `unlink()` during deployment teardown, after workers stop opening it; changing capacity requires a fresh name or removal of the old segment.

Survey and project contracts, the permission query, Auth0 Management API operations, Valkey wiring, speculative execution, and worker jobs are future feature work.

## Observability

`create_app()` builds logging, plugins and lifespans in place and declares the app with them. Ordinary Python logging writes to stderr at `FLOWFORM_LOGGING_LEVEL`, independently of telemetry.

`configure_observability(settings, engines)` in `app/integrations/observability.py` returns Litestar's [OpenTelemetry plugin](https://docs.litestar.dev/latest/reference/plugins/opentelemetry.html) and one instrumentation/cleanup lifespan. It returns empty plugin and lifespan lists unless `FLOWFORM_TRACING_ENABLED` is true; it is false by default. Enabled workers share one SDK resource between trace and log providers, use batch OTLP/gRPC exporters, and instrument HTTPX and both SQLAlchemy engines. The official [LoggingInstrumentor](https://opentelemetry-python-contrib.readthedocs.io/en/latest/instrumentation/logging/logging.html) installs and removes the OTLP log handler; it captures active trace and span IDs without adding correlation fields to every Python log record.

Use standard process environment variables for service resources, exporters, sampling and attribute limits; see `.env.example`. Set `OTEL_SERVICE_NAME=flowform-api` explicitly (otherwise the SDK uses its default service name). The SDK reads the process environment, so use `uv run --env-file .env ...` for values stored in `.env`.

Request spans use method-only names such as `GET`, avoiding resource IDs in span names without custom middleware. Health and metrics paths and ASGI send/receive spans are excluded. Readiness database queries suppress instrumentation. SQL bind parameter values are omitted by the standard SQLAlchemy instrumentor; literal SQL remains visible.

Export has no application privacy filter: URLs (including query strings), client addresses, log messages, nested attributes and exception details can contain sensitive data. Keep it disabled for real traffic until an export privacy policy and reliable sanitization boundary are in place. Method-only span names and SQL bind parameters do not provide that boundary.

When enabling OTLP, configure Alloy to forward logs to Loki and traces to Tempo, and exclude this application's container output from Docker-log collection into Loki. The console output remains useful locally; collecting it as well as OTLP would duplicate application logs. Alloy configuration is managed outside this repository. Configure Grafana correlation against the OTLP trace IDs rather than JSON console fields.

Use `logging.getLogger(__name__)` for logs, `trace.get_tracer(__name__)` for spans, and the normal named `audit_log` from `app.integrations.observability` for best-effort audit events. Durable audit records belong in the database.

Initialization assumes one app factory call per worker and no other owner of global OpenTelemetry providers or instrumentors. Shutdown removes instrumentors and flushes both providers; it does not reset SDK globals for another app instance. Tests explicitly reset both trace and logging globals between apps. The locked SQLAlchemy 2.1 release is covered by integration tests, with the instrumentor's outdated `<2.1` dependency check bypassed.

## Public surveys, AI drafts and submission management

- `GET /respondent/surveys?page=1&page_size=20` lists public survey metadata
  anonymously (maximum page size 100), including public surveys awaiting publication.
- `POST /surveys/ai-import` takes `{"prompt":"..."}` from a signed-in user and
  returns `{"content":...}` validated against the current survey document schema.
  It creates no database records. Set `FLOWFORM_OPENAI_API_KEY` and optionally
  `FLOWFORM_OPENAI_MODEL` (default `gpt-4.1-mini`). Missing configuration or a
  failed/invalid provider response returns 503. Provider response storage is disabled.
- `POST /projects/{project_id}/surveys/{survey_id}/submissions/export` downloads
  CSV (default) or JSON. Its body accepts `format`, `session_ids` (optional;
  an empty list exports nothing), and `include_decrypted_answer_values` (default
  false). Rows describe each session's survey fields; values and answer states
  appear only when requested. Exports over 10,000 sessions return 422 rather
  than a truncated file. CSV protects text cells against spreadsheet formulas.
- `DELETE /projects/{project_id}/surveys/{survey_id}/submissions/{session_id}`
  erases the encrypted response before deleting core session metadata and returns
  204. It preserves the subject and link consumption state. A locator-only marker
  with no answer data remains at the maximum revision to block outstanding save
  credentials. Core metadata remains available for retry if erasure or the core
  commit fails; the two databases do not share an atomic transaction.

Export and deletion both require a fresh `submission:view` permission check,
matching the legacy API's authorization. Their responses use `Cache-Control: no-store`.
