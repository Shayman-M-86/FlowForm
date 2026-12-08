# FlowForm Codebase Map

A living description of the components that exist today: what each owns, what it exposes, and who uses it. It complements `Claude.md`, which declares the architecture and the placement rules. This file records where things actually live.

**For agents**
- Read the relevant entries before changing code.
- When you add, remove, move, or change the responsibility of a component, update its entry in the same change.
- Describe ownership and contracts, not individual functions.
- Planned components go under [Not built yet](#not-built-yet), never in the main map.

Last verified against the repository: 2026-11-23. Known failing test: `test_provider_outage_does_not_execute_handler` (returns 401, expects 503).

## Layout

```
app/
├── api/             HTTP execution
│   ├── middleware/  authentication middleware
│   ├── before_send/ permission-token response hook
│   ├── guards/
│   │   ├── permissions/  permission guard, grant tokens, permission query
│   │   └── machine.py    machine client guard for machine-to-machine routes
│   └── extensions/  (empty)
├── features/        business operations (health, projects, project roles, members and invitations, account and account invitations, bare-bones surveys, user provisioning)
├── core/            app declaration, settings, resource lifecycle, dependency composition, error base
├── database/        engine/session config, migrations
├── models/          ORM mappings (orm/) and shared Literal vocabularies (schema/)
├── integrations/    external provider clients, observability (logs + traces)
├── capabilities/    reusable functionality independent of HTTP; email/ ships api.py and worker.py adapters
├── repositories/    shared queries (empty)
└── workers/         background workflows (empty)
```

## Request flow

1. `app/core/app.py`, the composition root, constructs settings, the HTTP client, database configs, telemetry and the permission and machine client guards in dependency order, and declares the Litestar app from them.
2. `Auth0AuthenticationMiddleware` (`api/middleware`) verifies the bearer token and sets `request.user` to the FlowForm user ID from the token's user claim, or None for a machine (client-credentials) token. See [authentication.md](authentication.md). Routes with `opt={"exclude_from_auth": True}` and `/schema` skip it.
3. Machine-to-machine routers register `require_machine_scope` (`api/guards/machine.py`) instead. User routers register `require_permission` (`api/guards/permissions`), which delegates to the shared `PermissionGuard` in application state. It reads the route's `opt` permission and resource, reuses the permission token if it applies, and otherwise calls `repository.get_grant`.
4. The route handler delegates to the feature's service, which uses `core_session` or `response_session`.
5. Application errors map to Problem Details responses in `app/api/errors.py`. The `attach_permission_token` hook adds a replacement permission token to 2xx responses.

---

## Components

### `app/core/app.py`: application declaration
**Responsibility:** Declares the Litestar application.
**Responsibility:** The composition root: constructs every shared resource once, in five labelled stages (settings, integrations, guards, capabilities, feature services), and declares the app from them.
**Owns:** `create_app()` (settings, the shared `httpx` client, the core and response database configs, telemetry, the `PermissionGuard` given the permission secret and the plugin's core session maker, the `MachineClientGuard` given the provisioning client ID, middleware, plugins, lifespans, dependencies), wired from the factory functions in `core/factory_functions.py`.
**Exposes:** The `create_app` factory, which uvicorn runs with `--factory`.
**Contract:** No network I/O during construction. Auth0 discovery and JWKS are fetched on first use. Database engines are disposed of by the SQLAlchemy plugin.
**Does not own:** The route list (`api/routers.py`), business logic.

### `app/core/factory_functions.py`: application configuration
**Responsibility:** The Litestar configuration and resource lifecycles `create_app` composes the app from.
**Owns:** `logging_config(settings)`, `cors_config(settings)` (None when no origins are configured), `openapi_config()` (title, version, Scalar renderer) and `http_lifespan`, which closes the shared HTTP client on shutdown.
**Consumers:** `core/app.py`.

### `app/api/routers.py`: router composition
**Responsibility:** Assembles the routers exposed by each feature.
**Owns:** `routers`, a list of the router instances exported by features, registered directly on the application.
**Does not own:** Feature URL prefixes, route grouping, tags, or guard attachment. These belong to each feature's `routes.py`.

### `app/api/errors.py`: HTTP error mapping
**Responsibility:** Translates application errors into HTTP Problem Details responses.
**Owns:** `EXCEPTION_HANDLERS`, one handler per error category that renders the response and logs failures. A new feature error subclasses a category and needs no wiring here.
**Exposes:** `EXCEPTION_HANDLERS`.
**Does not own:** Defining the errors. Those live in `core/errors.py` and each feature's `errors.py`.
**Consumers:** `core/app.py`.

### `app/api/middleware/authentication.py`: identity
**Responsibility:** Turns an `Authorization: Bearer` header into a verified FlowForm user, with no database lookup ([authentication.md](authentication.md)).
**Owns:** `Auth0AuthenticationMiddleware`. The mapping of failures to 401, including a user token without a valid user claim. The exclusion rule for public routes. `MACHINE_GRANT`, how a client-credentials token is recognised.
**Exposes:** `request.user` (`UserId`, or None for a machine token) and `request.auth` (verified access claims).
**Does not own:** HTTP and JWKS communication or signature checks, which belong to `integrations/auth0.py` and the Auth0 SDK. Also not permissions.
**Consumers:** `core/app.py` (runs on every request except excluded ones).

### `app/api/before_send/permission_token.py`: replacement token hook
**Responsibility:** Returns a refreshed permission token to the client.
**Owns:** `attach_permission_token`, a `before_send` hook. It acts on 2xx responses only and sets `Cache-Control: no-store`.
**Consumers:** `core/app.py` (runs on every response).

### `app/api/guards/permissions/`: resource permissions
**Responsibility:** Decides whether the authenticated user may perform a permission on a project or survey, and caches the decision as a signed token.
**Owns:**
- `guard.py`: `PermissionGuard(secret, sessions)`, the whole decision. Reads `opt["permission"]` (whose `project:`/`survey:` prefix sets the scope) and optional `opt["fresh"]`, the path IDs, the user, and the token header. Reuses a token that applies, otherwise opens a session and calls the repository. Raises `PermissionDeniedException` (403). Stores `request.state.permission` and `request.state.permission_token`.
- `tokens.py`: `Grant` (the single permission model, with `applies_to`), `issue(grant, secret)` and `read(token, secret)` (HS256; issuer, audience, purpose, 300 s lifetime, maximum length), and the header name `HEADER`.
- `repository.py`: `get_grant(session, user_id, project_id, survey_id)`. One query on `project_memberships` (no `users` join) selecting only permission names, built straight into a `Grant`. Project: the active membership's role permissions. Survey: those plus the survey role's permissions on that survey, which must belong to the project. Covered against real tables in `tests/test_permission_repository.py`.
- `repository.py`: `get_project_permissions(session, user_id, project_id)` reads sorted names for current permission inspection. It uses active membership and the project role directly, without constructing a grant or using cached tokens.
- `permission_set.py`: `PERMISSIONS`, every permission name grouped for routes. The `PermissionName` `Literal` itself lives in `app/models/schema/enums.py`, grouped by project, survey and submission. Routes use `PERMISSIONS.survey.view` and the like, never raw strings.

**Consumers:** Feature-owned routers (currently surveys) register `require_permission`, which delegates to the shared guard in `connection.app.state.permission_guard`. `core/app.py` constructs that guard and stores it in application state. `api/before_send/permission_token.py` uses `tokens.HEADER`.
**Contract:** The guard trusts `get_grant`, so it must return permissions for exactly the requested user, project, and survey, and check that the survey belongs to the project.
**Notes:** One shared instance. `__deepcopy__` returns itself because Litestar deep-copies routers on registration, which would otherwise copy the session factory and open a second pool. A session is opened only on a token miss. A guarded route without `permission`/`resource` fails with 500.

### `app/api/guards/user.py`: user-only routes
**Responsibility:** Rejects machine tokens on operations that require a user but no existing resource permission, such as project creation.
**Owns:** `require_user`, a Litestar guard that requires the verified user identity on the connection. Authentication still runs first.
**Consumers:** The projects router. FlowCheck pins the reviewed guard contract and records its user-identity guarantee.

### `app/api/guards/machine.py`: machine-to-machine routes
**Responsibility:** Admits only another service, never a user.
**Owns:** `MachineClientGuard(client_id)`. Passes a client-credentials token whose `azp` is `auth0_provisioning_client_id` and whose `scope` includes the route's `opt["scope"]`; otherwise 403. With no client configured, it refuses everything. A guarded route without `scope` fails with 500.
**Consumers:** `features/users` registers `require_machine_scope`, which delegates to `connection.app.state.machine_client_guard`, built by `core/app.py`.

### `app/api/execution/`: request execution
**Status:** Empty package. Reserved for execution coordination such as concurrent request work.

### `app/features/health/`: liveness and readiness
**Responsibility:** Infrastructure probes. It is also the reference for feature structure.
**Owns:** `/health/live` (process check). `/health/ready` (queries both databases). `HealthStatus`. `DatabaseUnavailableError`.
**Exposes:** A `router` that is public (`exclude_from_auth`).
**Does not own:** Session creation (database config) and the 503 mapping (`api/errors.py`).
**Structure:** `routes.py` → `service.py`, with `schemas.py` and `errors.py`. Features without queries have no repository.

### `app/features/projects/`: creation and membership-scoped reads
**Responsibility:** Project creation, listing, retrieval, and current permission inspection.
**Owns:** Four routes under `/projects`, feature-local request/response schemas, and project not-found, slug-conflict, and incomplete-catalogue errors. `ProjectService` owns the creation transaction: project, response-store record, Owner role, all catalogue permissions, and creator membership succeed together.
**Queries:** The repository uses explicit core queries. List/get require active membership; a role is optional. Slug conflicts are handled by a targeted PostgreSQL `ON CONFLICT` clause. Creation verifies that the full catalogue was assigned before committing.
**Wiring:** Core constructs one `ProjectService` from the response-store reference setting and places it in application state. `dependencies.py` exposes that instance through a provider scoped to this feature's router. Request sessions and user IDs are passed to methods.
**Permission inspection:** The route calls the API-owned permission query, returns sorted names (or an empty list), bypasses permission tokens, and disables response caching.
**Validation:** Mocked HTTP tests cover the boundary and user guard. Database execution for this implementation slice is deferred.

### `app/features/project_invitations/`: inviting members by email
**Responsibility:** Lists, sends and revokes a project's invitations. The invitee's side (accepting, declining) is `account_invitations`.
**Owns:** `GET`, `POST /projects/{project_id:int}/invitations` and `DELETE .../{invitation_id:int}`, all requiring `project:manage_members`. `InvitationRead` (pending invitations only, so no status or project fields).
**Rules:** An invitation is refused for an address that belongs to a member, or that already has a pending invitation (compared case-insensitively), and for the Owner role. Sending is two statements in one transaction: `get_send_facts` reads what the rules need (key-share locking the project, share-locking the role), the service enforces the rules in Python, then `insert_invitation` inserts with `ON CONFLICT DO NOTHING` against the partial unique index `uq_project_invitations_pending_email`, so concurrent sends to one address cannot both insert. Revoking updates a pending invitation to `revoked` and reads existence only when nothing changed (404 vs 409). `tests/test_project_invitations_postgres.py` runs the queries when `FLOWFORM_TEST_POSTGRES_URL` is set.
**Email:** The invitee is emailed (`project_member_invite`) before the transaction commits, so an invitation that could not be sent is rolled back. The link is `{site_url}/invitations/{token}`; only the token's SHA-256 hash is stored.
**Wiring:** `InvitationService` is a `FeatureService` built in `create_app` from `EmailService` and `settings.site_url`; routes receive it as `invitation_service`.

### `app/features/account_invitations/`: the invitee's invitations
**Responsibility:** Lets a user list, accept and decline the invitations addressed to their email, by invitation id (the inbox) or by the emailed token (the invitation page).
**Owns:** Under `/account/invitations`: `GET` (pending, oldest first), `POST /{invitation_id:int}/accept`, `POST /{invitation_id:int}/decline` and `POST /resolve/{token}/accept`, behind `require_user`; and `GET /resolve/{token}` (`InvitationPreview`), which is public (`exclude_from_auth`) so the page can show the invitation before sign-in. `MyInvitationRead`, `MembershipRead`.
**Rules:** An invitation is the user's when addressed to their `users.email`, compared case-insensitively; anyone else's is 404. The inbox routes need a verified email (FlowForm's record, else Auth0's word for the same address, recorded), so a sign-up with someone else's address cannot see or act on their invitations. Accepting by token proves the mailbox: it records `email_verified` and, after the commit, marks the address verified in Auth0 when Auth0 holds the same one (best effort, logged on failure). Only a pending invitation is accepted or declined (409 otherwise). Accepting is plain statements in one transaction: update the invitation to `accepted` with `RETURNING` (no match: read its status for 404 vs 409), then insert the membership with the invitation's role, `ON CONFLICT DO NOTHING` on user and project (already a member: 409, rolling back the accept). `tests/test_account_invitations_postgres.py` runs the queries when `FLOWFORM_TEST_POSTGRES_URL` is set.
**Wiring:** `AccountInvitationService(auth0_management)`, a `FeatureService` routes receive as `account_invitation_service`; the public preview is a module function.
**Not handled:** `expires_at` is returned but not enforced, since sending never sets it.

### `app/features/respondent_links/`: respondent survey access
**Responsibility:** Resolves a link to its survey and published document, and binds an authenticated link to its assigned account.
**Owns:** `POST /respondent/links/resolve` (optional user authentication) and `POST /respondent/links/verification/link` (a user is required).
**Rules:** Resolution is one joined read. It refuses inactive, expired and used assigned links, general links to private surveys, unpublished/deleted/empty versions, missing response stores and unmatched authenticated accounts. It never consumes a link or starts a submission session. Responses contain link metadata, respondent survey metadata and `{version_id, content}`; credentials and subject email addresses are not echoed.
**Verification:** Reads the link and resolves the assigned and canonical subjects together, without locks, checks account/email ownership, consolidates an existing subject for the same account, then binds the account. Recognition keeps a valid matching cookie; otherwise it rotates it, merging anonymous continuity only when it does not belong to another account. All database writes share one transaction. A concurrent change to the same subjects is refused by `project_subjects`' constraints, or by the account bind's check that the subject has no account yet. That refusal is a 409 `SubjectChangedError`. Session start claims an assigned link with a conditional update (`used_at IS NULL`). Recognition credentials are stored as SHA-256 hashes; the raw credential is issued only in the Secure, HttpOnly, SameSite=Lax cookie scoped to `/respondent` for one year. The service stays in one cohesive file.
**Validation:** `tests/test_respondent_links.py` covers HTTP, access rules, binding and recognition with mocked repositories. Real PostgreSQL execution remains deferred.

### `app/features/account/`: the acting user's account
**Responsibility:** Profile, email, username, password, MFA, email verification and deletion of the user's own account, in FlowForm and in Auth0.
**Owns:** Under `/account`, behind `require_user`: `GET`/`PATCH /profile` (`ProfileRead`), `POST /change-email`, `/change-username`, `/change-password` (`PasswordChangeTicket`, Auth0's hosted page), `/clear-mfa`, `/resend-verification`, `/check-verification` (`EmailVerificationRead`) and `DELETE /account`.
**Rules:** Where both sides change, the local write runs inside the transaction, then the Auth0 call, then the commit: an Auth0 failure rolls the write back, and only a failed commit after Auth0 succeeded leaves them apart (a retry repairs it). `display_name` is kept in both; `nickname`, `picture` and `username` only in Auth0. Changing the email sets `email_verified` false here and in Auth0, which emails the new address a link; the current address is a no-op. Deletion is refused while the user holds the Owner role in a project (delete the project first); it deletes the row (memberships cascade, references are cleared), then the Auth0 identity (idempotent), then commits. A token naming a deleted user gets 404. Verification checks trust the local flag when true; otherwise they query Auth0 for the same address and record a positive answer. Negative answers are not cached, so verification can be retried immediately.
**Wiring:** `AccountService(auth0_management)`, a `FeatureService` routes receive as `account_service`. `tests/test_account_postgres.py` runs the workflows on PostgreSQL with Auth0 faked.

### `app/features/surveys/`: surveys (bare-bones)
**Responsibility:** Survey operations within a project.
**Owns:** `GET /projects/{project_id:int}/surveys/{survey_id:int}` (`survey:view`), `SurveyRead`, and a service that echoes the IDs until a survey table exists.
**Exposes:** `router`, which owns the survey URL prefix, handlers, tags, and guard attachment. `api/routers.py` includes it directly.

### `app/features/users/`: user provisioning
**Responsibility:** Creates the FlowForm user for an Auth0 user on first sign-in.
**Owns:** `POST /users/provision` (machine client guard, scope `users:provision`, left out of OpenAPI), called only by the Auth0 Post-Login Action in `infra/auth0/actions/provision-user.js`. `create_or_get_user`: `INSERT ... ON CONFLICT (auth0_user_id) DO NOTHING RETURNING id`, then a select when the user already existed. Idempotent; an existing row is not updated.
**Structure:** `routes.py` → `service.py` (owns the transaction) → `repository.py`, with `schemas.py`. The upsert is PostgreSQL-only; `tests/test_user_provisioning_postgres.py` runs it when `FLOWFORM_TEST_POSTGRES_URL` is set.

### `app/core/settings.py`: configuration
**Responsibility:** Typed, validated application configuration.
**Owns:** `Settings`, read from `FLOWFORM_*` environment variables and `.env`. Validation of the Auth0 issuer, the permission signing secret, and the database URLs.
**Exposes:** An immutable settings object. Secrets are `SecretStr`.
**Consumers:** Everything that is configured at startup.

### `app/core/errors.py`: common error base
**Responsibility:** `ApplicationError`, the base class for expected application failures.
**Does not own:** HTTP status mapping (`api/errors.py`).

### `app/database/config.py`: engines and sessions
**Responsibility:** Configures the two databases and their sessions for Litestar.
**Owns:** `database_configs()`, which returns the core and response `DatabaseConfig` pair. Dependency keys `core_engine`, `core_session`, `response_engine`, and `response_session`. Engine disposal on shutdown.
**Exposes:** Named session dependencies for routes.
**Does not own:** Transaction decisions. Services and workers own those.
**Contract:** Core and response databases stay separate, and concurrent tasks never share one `AsyncSession`.

### `app/models/orm/`: table mappings
**Responsibility:** SQLAlchemy dataclass mappings (`MappedAsDataclass`). Columns are typed with the shared aliases from `app/models/schema/types.py` and `enums.py`.
**Owns:**
- `base.py`: `CoreBase`, `ResponseBase`, and `TimestampMixin` (`created_at`, `updated_at`).
- `user.py`: `User` (keyed to Auth0 by `auth0_user_id`).
- `permission.py`: `Permission` (one row per permission name).
- `project.py`: `Project`, `ProjectRole`, `ProjectMembership`, `project_role_permissions`.
- `survey.py`: `Survey`, `SurveyVersion`.
- `survey_role.py`: `SurveyRole`, `SurveyMembershipRole`, `survey_role_permissions`.
- `survey_link.py`: `SurveyLink` (assigned to a subject).
- `project_subject.py`: `ProjectSubject` (one person in a project; a participant while `enrolled_at` is set), `ProjectSubjectToken`.

**Contract:** New ORM modules must be imported in `app/models/orm/__init__.py` so Alembic autogeneration sees them. Only constraints SQLAlchemy needs live here; the SQL schema file is the source of truth. Some server defaults (`gen_random_uuid`) are PostgreSQL-only.
**Gaps:** `ResponseBase` has no tables.


### `app/models/schema/`: shared field types and vocabularies
**Responsibility:** Field types shared by the ORM and API layers, so neither imports from the other.
**Owns:**
- `types.py`: PEP 695 `type` aliases built with `Annotated` and Pydantic constraints (`DatabaseId`, `Email`, `Slug`, `ProjectName`, `SurveyTitle`, `Timestamp`, and so on). Fields that mean the same thing share one type.
- `limits.py`: `SHORT_TEXT` (100), `MEDIUM_TEXT` (255), `LONG_TEXT` (2,000). String types take their lengths from here.
- `permissions.py`: The shared `PERMISSIONS` catalogue used by API guards, permission seeding, and project ownership setup. The existing API `permission_set.py` re-exports it.
- `enums.py`: `Literal` value sets: those mirroring database CHECK constraints (statuses, visibilities, link types, presentation styles) and the permission names (`PermissionName`, `ProjectPermission`, `SurveyPermission`).

**Contract:** Pydantic enforces the constraints when request models validate. SQLAlchemy ignores them: every ORM column declares its SQL type explicitly, and there is no `type_annotation_map`. Limits that must hold for every writer also need a database CHECK constraint.
**Consumers:** Every ORM column. `api/guards/permissions/permission_set.py` re-exports the permission `Literal`s.
### `app/database/seed_permissions.py`: explicit catalogue setup
**Responsibility:** Seeds every shared permission name into an existing core schema, preserving existing rows.
**Execution:** `uv run --env-file .env python -m app.database.seed_permissions`. Owns its session, transaction, and engine cleanup. Never called by application startup or feature requests.
**Status:** Written but not executed against a database in the projects slice.

### `app/database/migrations/`: schema history
**Responsibility:** Alembic environment with independent `core` and `response` histories.
**Owns:** `env.py`, `script.py.mako`, and the `core/` and `response/` version directories (both empty).
**Commands:** `uv run alembic -n core|response upgrade head`.

### `app/integrations/auth0/management.py`: Auth0 Management API
**Responsibility:** The account operations FlowForm performs on a user's Auth0 identity: profile, email, username, password-change ticket, MFA authenticators, verification email and status, deletion.
**Owns:** `Auth0Management` and `create_auth0_management(settings, http)`, built in `create_app`'s integrations stage. Uses the official SDK's `AsyncAuth0` with `AsyncTokenProvider` (the SDK's `AsyncManagementClient` fetches tokens synchronously, blocking the event loop) over the app's shared HTTP client. No SDK retries: the SDK would wait out a 429's `Retry-After` for up to 60 seconds inside a user's request.
**Errors:** `errors.py` translates every failure: unreachable, 5xx or unreadable → `IdentityProviderUnavailableError` (503); 429 → `IdentityProviderBusyError` (503); our credentials or scopes refused → `AccountManagementMisconfiguredError` (500); 409 → `IdentityConflictError`; a 400 the user's connection cannot support → `AccountChangeUnsupportedError` (422), any other 400 → `AccountChangeRejectedError` (422). Unconfigured operations raise `AccountManagementNotConfiguredError` (503). The exception is `mark_email_verified(user_id, email)`: it mirrors a committed proof only for the same address in Auth0 and logs failures instead. Logs carry status and error code only.
**Configuration:** `FLOWFORM_AUTH0_MANAGEMENT_CLIENT_ID` and `_CLIENT_SECRET` (both or neither), and `FLOWFORM_AUTH0_MANAGEMENT_DOMAIN` (default: the issuer's host; set it to the canonical tenant domain when the issuer is a custom domain). See [authentication.md](authentication.md#management-api).

### `app/integrations/auth0/auth0.py`: Auth0 token verification client
**Responsibility:** Builds the Auth0 API client.
**Owns:** `create_auth0_client()`, which configures domain, audience, and an `httpx`-backed fetch hook.
**Exposes:** An `ApiClient` from the official Auth0 SDK. The SDK does discovery, JWKS caching, RS256 verification, and standard claim validation.
**Does not own:** Application permissions and HTTP response construction.
**Consumers:** The authentication middleware, which builds its client from settings and the coordinator's shared HTTP client.
**Note:** This module is thin by design. Do not reimplement JWT verification here.


### `app/integrations/observability.py`: logs and traces, correlated
**Responsibility:** Configure the OpenTelemetry SDK and official instrumentors in one module.
**Owns:** `configure_observability(settings, engines)`, returning plugin and lifespan lists (both empty when disabled). Enabled workers get a shared resource, global trace and log providers, batch OTLP/gRPC exporters, Litestar's `OpenTelemetryPlugin`, and one lifespan for SQLAlchemy, HTTPX and `LoggingInstrumentor`. Shutdown removes instrumentors and flushes providers. `audit_log` is a standard named Python logger.
**Configuration:** `create_app()` passes `Settings` directly to the configurator and adds its plugins and lifespan to the app's. It configures ordinary stderr logging separately using `FLOWFORM_LOG_LEVEL`. `core/app.py` consumes these products without telemetry branching. `OTEL_SDK_DISABLED` defaults to true; service naming, exporters, sampling and limits use standard SDK environment variables. See `.env.example`.
**Request tracing:** Method-only names avoid IDs in span names. Health/metrics paths and send/receive spans are excluded; readiness queries suppress instrumentation. There is no custom route-naming middleware.
**Privacy:** Export is opt-in and has no application sanitization filter. URLs, client addresses, log messages, nested attributes, SQL literals and exception details may contain sensitive data. A privacy policy and reliable sanitization boundary are required before exporting real traffic.
**Consumers:** `core/app.py`. Features use standard Python logging and `trace.get_tracer(__name__)`; the permission guard records `authorization.check`.
**Deployment:** Alloy forwards OTLP logs to Loki and traces to Tempo. Exclude this app from Docker-log collection into Loki to avoid duplicates; Alloy configuration is outside this repository.
**Lifecycle:** One initialization per worker, without another owner of global providers or instrumentors. Shutdown does not reset SDK globals; tests reset trace and logging globals explicitly. The SQLAlchemy instrumentor uses `skip_dep_check=True` because it declares `sqlalchemy < 2.1`; integration tests cover the locked 2.1 release.

---

## Not built yet

| Area | Placeholder | Intended role |
| --- | --- | --- |
| Survey persistence and remaining project administration | `app/features/` | Updates/deletion, roles, members, invitations, subjects, and participants |
| Shared capabilities | `app/capabilities/` | Encryption, token signing, email |
| Shared queries | `app/repositories/` | Queries reused across features (only `users.py` so far) |
| Shared models | `app/models/` | Transport-independent data structures beyond `orm` and `schema` |
| Background workflows | `app/workers/` | Jobs, retries, queue handling |
| Valkey, KMS, SES | `app/integrations/` | Provider clients |

## Drift from `Claude.md`

