# FlowForm API

FlowForm is a feature-based modular monolith built with Litestar and Python 3.14.

## Run locally

Install [uv](https://docs.astral.sh/uv/getting-started/installation/). Copy `.env.example` to `.env` and fill in the required settings, including a dedicated random signing secret of at least 32 bytes. The example explicitly selects health mode while the SQL permission resolver is pending. Run from the repository root.

```sh
uv sync --locked
uv run uvicorn app.api.app:create_app --factory --reload --no-access-log
```

- [API documentation](http://127.0.0.1:8000/schema) and [OpenAPI JSON](http://127.0.0.1:8000/schema/openapi.json)
- [Liveness](http://127.0.0.1:8000/health/live) checks the API process.
- [Readiness](http://127.0.0.1:8000/health/ready) queries both databases and returns HTTP 503 if either check fails.

Both database URLs are required. The example environment explicitly selects separate local SQLite files. Set `FLOWFORM_CORE_DATABASE_URL` and `FLOWFORM_RESPONSE_DATABASE_URL` to the corresponding `postgresql+asyncpg://` URLs when using PostgreSQL. Environment variables override values in `.env`. `FLOWFORM_LOG_LEVEL` controls application logging and defaults to `INFO`.

## Architecture

| Package | Responsibility |
| --- | --- |
| `app/api` | App composition, HTTP error mapping, and request execution |
| `app/api/security` | Authentication, authorization, and permission tokens |
| `app/features` | Feature-owned routes, contracts, services, queries, and errors |
| `app/core` | Settings and common application errors |
| `app/database` | Engine and session configuration and migrations |
| `app/database/orm` | SQLAlchemy bases and table mappings |
| `app/workers` | Background, scheduled, and queue-driven workflows |
| `app/capabilities`, `app/repositories` | Reusable behavior and shared queries |
| `app/integrations`, `app/observability` | External provider clients and application instrumentation |

The health feature shows the routing, dependency injection, and error mapping conventions. As new features need shared services, construct them at startup and inject the existing instances with Litestar providers scoped to their consumers. Pass request-specific state to service methods.

Keep request and response schemas in each feature's `schemas.py`. Add `app/schemas` when a transport-independent schema is shared across features or workers.

Use `core_session` and `response_session` as named Litestar dependencies. Advanced Alchemy manages request session cleanup. Features and worker workflows own their transactions, typically with `async with session.begin():`. Pass that session to repositories and use a separate session for each concurrent database task. Workers can open their own sessions with `config.get_session()` and own the engine lifecycle of their process.

## Database migrations

Use `CoreBase` for core tables and `ResponseBase` for response tables. Register new ORM modules in `app/database/orm/__init__.py` so Alembic autogeneration sees the mapped tables. The two databases have independent migration histories. Run migrations explicitly before starting an API version that requires them.

```sh
uv run alembic -n core upgrade head
uv run alembic -n response upgrade head
```

Generate a revision against the database whose models changed.

```sh
uv run alembic -n core revision --autogenerate -m "describe the core schema change"
```

## Checks

```sh
uv run ruff check .
uv run ruff format --check .
uv run python -m pytest
```

## Authentication and authorization

Everything lives in `app/api/security`, organised by responsibility.

| Module | Owns |
| --- | --- |
| `authentication.py` | Auth0 middleware that puts the verified subject on `request.user` |
| `authorization.py` | The resolver protocol, the authorizer, the route guard, and the response hook that returns replacement tokens |
| `tokens.py` | `PermissionSnapshot`, the single permission model, and its JWT encoding |

Authentication uses the official [Auth0 API SDK](https://github.com/auth0/auth0-api-python). The lockfile currently selects its `1.0.0b11` beta release. The SDK handles OIDC discovery, JWKS caching, RS256 signature verification, and standard access-token claim validation. The SDK's `verify_request()` handles bearer-header parsing and token verification. FlowForm validates the subject and exposes it directly as a string.

Application construction lives in `app/api/app.py`. The Auth0 SDK client is built during app construction and passed directly to the authentication middleware. The authorizer is built alongside it and stored in Litestar state for guards. A pooled HTTP client supplies the SDK's fetch hook and closes on shutdown. Discovery and key retrieval happen on the first verification and are cached by the SDK. Provider outages return HTTP 503, and invalid access tokens return HTTP 401.

All database and authentication settings are required. API mode is the default and requires an explicit permission resolver during app construction. Use `FLOWFORM_APP_MODE=health` for infrastructure checks while the SQL resolver is pending. Health mode skips the authorizer. Health probes and OpenAPI work, authentication still applies to other routes, and permission guards cannot run. Authentication applies to new routes by default. Explicit public routes can declare `opt={"exclude_from_auth": True}`.

Resource authorization is declared with the permission guard factory. It validates permission configuration when the route is declared.

```python
from litestar import get
from app.api.security.authorization import require_permission

@get(
    "/projects/{project_id:uuid}/surveys/{survey_id:uuid}",
    guards=[require_permission("survey:read", resource="survey")],
)
async def get_survey(...):
    ...
```

Project guards default to `resource="project"` and require a `{project_id:uuid}` path parameter. Survey guards use `resource="survey"` and require both `{project_id:uuid}` and `{survey_id:uuid}`. These route contracts are covered by integration tests. `fresh=True` forces a resolver lookup for sensitive operations. The guard completes before the feature handler runs. The authenticated subject string is available as `request.user`, verified access claims as the `request.auth` dictionary, and the `PermissionSnapshot` as `request.state.permission`.

Supply a `PermissionResolver` implementation to `create_app(permission_resolver=...)`. Its `resolve(subject, project_id, survey_id)` method returns the complete effective `PermissionSnapshot` or `None` for denied access. The authorizer trusts that snapshot, so the resolver must return permissions for exactly the requested subject, project, and survey. It must check that the survey belongs to the requested project. The SQL implementation is the next step. API construction fails if this dependency is absent. Health mode provides an explicit way to run the infrastructure baseline.

After a successful lookup, a dedicated HS256 secret signs a resource permission JWT valid for five minutes. The token is bound to the authenticated subject, project, optional survey, issuer, audience, and token purpose. Role changes can take up to five minutes to affect cached decisions. Signing and verification live in the tokens module. The authorizer decides whether verified claims match the subject and resource. Changing the permission secret invalidates existing permission tokens.

Clients send Auth0 tokens through `Authorization: Bearer ...` and permission tokens through `FlowForm-Permission-Token`. Missing, invalid, expired, or incorrectly scoped permission tokens trigger a fresh lookup. A valid token with insufficient permissions receives HTTP 403. Replacement tokens appear on successful HTTP 2xx responses with `Cache-Control: no-store`. Errors and redirects receive no replacement. Configure explicit CORS origins to allow the header and expose replacements to browser clients.

Survey and project contracts, the SQL resolver, Auth0 Management API operations, Valkey wiring, speculative execution, worker jobs, and telemetry exporters are future feature work.
