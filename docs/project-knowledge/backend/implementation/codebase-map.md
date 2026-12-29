---
title: "FlowForm Codebase Map"
aliases: ["FlowForm Codebase Map"]
document_type: implementation
status: draft
authority: canonical
verified_evidence_digest: null
last_edited: 2026-12-30
tags: [backend]
related_code: ["../../../../backend/app/core/app.py"]
change_triggers: []
related_docs: ["Backend implementation documentation"]
---

# FlowForm Codebase Map

A living description of the components that exist today: what each owns, what it exposes, and who uses it. It complements `Claude.md`, which declares the architecture and the placement rules. This file records where things actually live.

**For agents**
- Read the relevant entries before changing code.
- When you add, remove, move, or change the responsibility of a component, update its entry in the same change.
- Describe ownership and contracts, not individual functions.
- Planned components go under [Not built yet](#not-built-yet), never in the main map.

Feature entries last verified against the repository: 2026-12-09; other entries: 2026-11-23. Known failing test: `test_provider_outage_does_not_execute_handler` (returns 401, expects 503).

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
├── features/        business operations: health, projects (roles, members, invitations, survey access), subjects, surveys (versions, links, AI import), respondent, submissions, account (invitations, provisioning)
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

### `app/helpers.py`: small shared helpers
**Owns:** `encode_base64url` and `decode_base64url` (unpadded base64url), used by the submission credential, the compiled answer-definitions claim and invitation welcome pages.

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
**Does not own:** Feature URL prefixes, route grouping, tags, or guard attachment. These belong to each feature's routes module (`routes.py` or `routes/`).

### `app/api/errors.py`: HTTP error mapping
**Responsibility:** Translates application errors into HTTP Problem Details responses.
**Owns:** `EXCEPTION_HANDLERS`, one handler per error category that renders the response and logs failures. A new feature error subclasses a category and needs no wiring here.
**Exposes:** `EXCEPTION_HANDLERS`.
**Does not own:** Defining the errors. Those live in `core/errors.py` and each feature's `errors.py`.
**Consumers:** `core/app.py`.

### `app/api/problems.py`: error documentation
**Responsibility:** Documents every operation's error responses in OpenAPI as the problem details the API sends, derived from the route so routes declare nothing.
**Owns:** `ProblemDetails` and `ValidationProblem` (the documented bodies) and `error_responses`: 400 (input), 413 (body), 401 (authenticates), 403 (guards) and `default` for a handler.
**Consumers:** `api/openapi.py`.

### `app/api/openapi.py`: route documentation
**Responsibility:** Fills in OpenAPI documentation every route would otherwise have to declare.
**Owns:** `RouteDocumentation`, a route-receiving plugin that sets each handler's `responses` (from `api/problems.py`) and `security` (from `security_for` in the authentication middleware). A handler's own entries win.
**Consumers:** `core/app.py`.

### `app/api/middleware/authentication.py`: identity
**Responsibility:** Turns an `Authorization: Bearer` header into a verified FlowForm user, with no database lookup ([authentication.md](authentication.md)).
**Owns:** `Auth0AuthenticationMiddleware`. The mapping of failures to 401, including a user token without a valid user claim. The exclusion rule for public routes. `MACHINE_GRANT`, how a client-credentials token is recognised. How a route's authentication is documented in OpenAPI: `SECURITY_SCHEMES`, `authenticates` and `security_for`.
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
- `tokens.py`: `Grant` (the single permission model, with `applies_to`), `PermissionTokens(secret).issue(grant)` and `.read(token)` (the local JWT profile; invalid tokens trigger a database lookup), and the header name `HEADER`.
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
**Consumers:** `features/account` (`user_router`) registers `require_machine_scope`, which delegates to `connection.app.state.machine_client_guard`, built by `core/app.py`.

### `app/api/execution/`: request execution
**Status:** Empty package. Reserved for execution coordination such as concurrent request work.

### Feature layout
Features group related areas rather than one folder per resource. A feature with one area has `routes.py`, `service.py` and `repository.py`. A feature with several splits them into `routes/`, `services/` and `repositories/` packages, one module per area, and keeps one `schemas.py` and `errors.py`. Every router sets `path=""`; each route carries its full path, built from the module's `ROUTE` constant declared directly above the first route of its group (`ROUTE = "/projects/{project_id:int}"`, then `@get(ROUTE + "/members")`). `api/routers.py` registers the routers in a fixed order.

### `app/features/health/`: liveness and readiness
**Responsibility:** Infrastructure probes. It is also the reference for a single-area feature.
**Owns:** `/health/live` (process check). `/health/ready` (queries both databases). `HealthStatusResponse`. `DatabaseUnavailableError`.
**Exposes:** A `router` that is public (`exclude_from_auth`).
**Does not own:** Session creation (database config) and the 503 mapping (`api/errors.py`).
**Structure:** `routes.py` → `service.py`, with `schemas.py` and `errors.py`. Features without queries have no repository.

### `app/features/projects/`: projects, their team and survey access
**Responsibility:** Project creation, reads, updates and deletion; project roles; members; invitations sent by the project; survey roles and survey members.
**Structure:**
- `routes/projects.py`: `router` (`/projects`, `/projects/{project_id}`, `/my-permissions`) and `role_router` (`/projects/{project_id}/roles`).
- `routes/team.py`: `member_router` (`/members`) and `invitation_router` (`/invitations`), both requiring `project:manage_members`.
- `routes/surveys.py`: `survey_role_router` (`/survey-roles`) and `survey_member_router` (`/surveys/{survey_id}/members`).
- `services/` and `repositories/`: `projects`, `roles` (project and survey roles, functions prefixed `*_project_*` / `*_survey_*`), `members` (project and survey members) and `invitations`.

**Creation:** `ProjectService` owns the creation transaction: project, response-store record, Owner role, all catalogue permissions, and creator membership succeed together. Slug conflicts are handled by a targeted PostgreSQL `ON CONFLICT` clause, and creation verifies that the full catalogue was assigned before committing.
**Queries:** The repository uses explicit core queries. List/get require active membership; a role is optional. Slug conflicts are handled by a targeted PostgreSQL `ON CONFLICT` clause. Creation verifies that the full catalogue was assigned before committing.
**Permission inspection:** The route calls the API-owned permission query, returns sorted names (or an empty list), bypasses permission tokens, and disables response caching.
**Roles and members:** The Owner (system) role cannot be edited, deleted or assigned. Members cannot change or remove themselves, and the owner keeps their role and stays active. Foreign-key violations map to not-found errors through `MISSING_REFERENCE` (`repositories/members.py`) and `app/database/integrity.py`.
**Invitations:** Lists, sends and revokes a project's invitations; the invitee's side is in `account`. `InvitationResponse` covers pending invitations only.
**Rules:** An invitation is refused for an address that belongs to a member, or that already has a pending invitation (compared case-insensitively), and for the Owner role. Sending is two statements in one transaction: `get_send_facts` reads what the rules need, the service enforces the rules in Python, then `insert_invitation` inserts with `ON CONFLICT DO NOTHING` against the partial unique index `uq_project_invitations_pending_email`, so concurrent sends to one address cannot both insert. Revoking updates a pending invitation to `revoked` and reads existence only when nothing changed (404 vs 409). `tests/test_project_invitations_postgres.py` runs the queries when `FLOWFORM_TEST_POSTGRES_URL` is set.
**Email:** The invitee is emailed (`project_member_invite`) before the transaction commits, so an invitation that could not be sent is rolled back. The link is `{site_url}/invitations/{token}`; only the token's SHA-256 hash is stored.
**Wiring:** `ProjectService` and `InvitationService` (`EmailService`, `settings.site_url`) are `FeatureService`s built in `create_app`; the role and member services are module functions.

### `app/features/subjects/`: subjects and participants
**Responsibility:** The people known to a project (`project_subjects`), and the enrolled subset, participants.
**Owns:** `router` (`GET /projects/{project_id}/subjects`, `GET`/`PATCH .../subjects/{subject_id:uuid}`) and `participant_router` (`GET`/`POST .../participants`, `PATCH`/`DELETE .../participants/{participant_id:uuid}`). Unenrolling keeps the subject row. `SubjectNotFoundError`, `ParticipantNotFoundError`, `SubjectCodeConflictError`.
**Structure:** `routes.py` → `service.py` → `repository.py`.

### `app/features/surveys/`: surveys, versions and links
**Responsibility:** Survey operations within a project, their document versions, the links respondents open, and AI import. `Survey.title` is the current catalogue/Studio label; `SurveyContent.title` is the respondent heading pinned to a document version. They may differ, and renaming a survey does not edit historical documents.
**Structure:**
- `routes/surveys.py`: `router` (`/projects/{project_id}/surveys`, survey reads, updates, deletion and `/my-permissions`) and `ai_import_router` (`POST /surveys/ai-import`).
- `routes/versions.py`: one `router` for `/projects/{project_id}/surveys/{survey_id}/versions`, including draft content, `publish` and `archive`.
- `routes/links.py`: `router` for `.../surveys/{survey_id}/links`, including the link URL and `send-email`.
- `services/`: `surveys`, `compilation` (builds the published version's trusted answer definitions and encoded claim), `versions` (drafting and publishing; publishing compares the draft revision and current publication before switching), `links` (`SurveyLinkService`) and `ai_import` (`AIImportService`). `repositories/`: `surveys`, `versions` and `links`.

### `app/features/respondent/`: the respondent's side
**Responsibility:** Resolves a link or a public survey to its published document, lists public surveys, binds an authenticated link to its account, and runs submission sessions and snapshot saves.
**Owns:** `routes.py` with `resolution_router` (`POST /respondent/links/resolve`, `POST /respondent/public-surveys/resolve`), `catalogue_router` (`GET /respondent/surveys`), `session_router` (`POST /respondent/submission-sessions`, `.../current/complete`) and `snapshot_router` (`PUT /respondent/submission-sessions/current/snapshot`).
**Structure:** `services/identity.py` (recognition cookie, `token_hash`), `services/resolution.py` (`RespondentLinkService`, `list_public_surveys`), `services/sessions.py` (`SessionService`), `services/snapshots.py` (answer validation and `SnapshotService`, which stores through `app/repositories/responses.py`'s `save_snapshot`); `repositories/resolution.py` and `repositories/sessions.py`.
**Rules:** Resolution is one joined read. It refuses inactive, expired and used assigned links, general links to private surveys, unpublished/deleted/empty versions, missing response stores and unmatched authenticated accounts. It never consumes a link or starts a submission session. Link and public resolution return the same shape: the survey `{id, title}`, `{version_id, content}` and the survey access token; submission start does not repeat the document; link metadata, credentials and subject email addresses are not echoed.
**Verification:** Reads the link and resolves the assigned and canonical subjects together, without locks, checks account/email ownership, consolidates an existing subject for the same account, then binds the account. Recognition keeps a valid matching cookie; otherwise it rotates it, merging anonymous continuity only when it does not belong to another account. All database writes share one transaction. A concurrent change to the same subjects is refused by `project_subjects`' constraints, or by the account bind's check that the subject has no account yet. That refusal is a 409 `SubjectChangedError`. Session start claims an assigned link with a conditional update (`used_at IS NULL`). Recognition credentials are stored as SHA-256 hashes; the raw credential is issued only in the Secure, HttpOnly, SameSite=Lax cookie scoped to `/respondent` for one year.

### `app/features/submissions/`: reading submitted responses
**Responsibility:** Lists, reads, exports and deletes a survey's submissions.
**Owns:** `router` under `/projects/{project_id}/surveys/{survey_id}/submissions`: list, `/{session_id:uuid}/response`, `POST /export` and `DELETE /{session_id:uuid}`, all `no-store`.
**Structure:** `routes.py` → `service.py` → `repository.py`, with `services/export.py` for answer rows, formatting and batch snapshot recovery. Export extracts only field keys/readable IDs from stored document JSON, once per version, without rebuilding authored models. Linkage/private survey keys are opened once per key version per batch, with no cross-batch secret cache. Plaintext remains opt-in.

### `app/features/account/`: the acting user's account, invitations and provisioning
**Responsibility:** Profile, email, username, password, MFA, email verification and deletion of the user's own account, in FlowForm and in Auth0; the invitations addressed to the user; user provisioning.
**Structure:** `routes/account.py` (`router` under `/account`, and `user_router` for `/users/provision`), `routes/invitations.py` (`invitation_router` and the public `public_invitation_router` under `/account/invitations`), `services/account.py` (`AccountService`, `provision_user`), `services/invitations.py` (`AccountInvitationService`, `preview_invitation`), and one `repository.py`.
**Account:** Behind `require_user`: `GET`/`PATCH /account/profile` (`ProfileResponse`), `POST /change-email`, `/change-username`, `/change-password` (`PasswordChangeTicketResponse`, Auth0's hosted page), `/clear-mfa`, `/resend-verification`, `/check-verification` (`EmailVerificationResponse`) and `DELETE /account`.
**Rules:** Where both sides change, the local write runs inside the transaction, then the Auth0 call, then the commit: an Auth0 failure rolls the write back, and only a failed commit after Auth0 succeeded leaves them apart (a retry repairs it). `display_name` is kept in both; `nickname`, `picture` and `username` only in Auth0. Changing the email sets `email_verified` false here and in Auth0, which emails the new address a link; the current address is a no-op. Deletion is refused while the user holds the Owner role in a project (delete the project first); it deletes the row (memberships cascade, references are cleared), then the Auth0 identity (idempotent), then commits. A token naming a deleted user gets 404. Verification checks trust the local flag when true; otherwise they query Auth0 for the same address and record a positive answer. Negative answers are not cached, so verification can be retried immediately.
**Invitations:** Lets a user list, accept and decline the invitations addressed to their email, by invitation id (the inbox) or by the emailed token (the invitation page): `GET /account/invitations` (pending, oldest first), `POST /{invitation_id:int}/accept`, `/decline` and `POST /resolve/{token}/accept` behind `require_user`, and `GET /resolve/{token}` (`InvitationPreviewResponse`), public so the page can show the invitation before sign-in.
**Rules:** An invitation is the user's when addressed to their `users.email`, compared case-insensitively. The inbox routes need a verified email (FlowForm's record, else Auth0's word for the same address, recorded), so a sign-up with someone else's address cannot see or act on their invitations. Accepting by token proves the mailbox: it records `email_verified` and, after the commit, marks the address verified in Auth0 when Auth0 holds the same one (best effort, logged on failure). Only a pending invitation of the user's is accepted or declined. One error answers every other case, `InvitationUnavailableError` (409): an unknown id or token, another user's invitation, or one no longer pending; no route reads an invitation's status to tell them apart. The public preview gives the same 409 for an unknown token. Accepting is plain statements in one transaction: update the invitation to `accepted` with `RETURNING` (no match: 409), then insert the membership with the invitation's role, `ON CONFLICT DO NOTHING` on user and project (already a member: 409, rolling back the accept). Declining is one conditional update, 409 when nothing matched. `tests/test_account_invitations_postgres.py` runs the queries when `FLOWFORM_TEST_POSTGRES_URL` is set.
**Not handled:** `expires_at` is returned but not enforced, since sending never sets it.
**Provisioning:** `POST /users/provision` (machine client guard, scope `users:provision`, left out of OpenAPI), called only by the Auth0 Post-Login Action in `infra/auth0/actions/provision-user.js`. `INSERT ... ON CONFLICT (auth0_user_id) DO NOTHING RETURNING id`, then a select when the user already existed. Idempotent; an existing row is not updated.
**Wiring:** `AccountService(auth0_management)` and `AccountInvitationService(auth0_management)` are `FeatureService`s routes receive as `account_service` and `account_invitation_service`. `tests/test_account_postgres.py`, `tests/test_account_invitations_postgres.py` and `tests/test_user_provisioning_postgres.py` run the queries when `FLOWFORM_TEST_POSTGRES_URL` is set.

### `app/core/settings.py`: configuration
**Responsibility:** Typed, validated application configuration.
**Owns:** `Settings`, with two roots named after the variable prefixes: `flowform` (from `FLOWFORM_*`) and `database` (from `DATABASE_*`). A name splits on its first two underscores into prefix, group and field (`FLOWFORM_AUTH0_MGMT_ID` is `flowform.auth0.mgmt_id`), so group names are single words; these are the names the deployment contract (`infra/contracts/runtime-parameters.json` in the FlowForm repository) already sets. Sources in order: environment, `.env`, then Docker secret files in `/run/secrets` named after their variable (`SecretFiles`). A database is a full URL or PostgreSQL parts (`host`, `port`, `name`, `app_user`, `app_password`), password authentication only. With `env` staging or prod, an HTTPS site URL and explicit CORS origins are required. `EnvironmentSettings` holds the shared loading rules; the retention worker's `CleanupSettings` reuses it with only the groups it needs.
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

**Contract:** ORM mappings stay concerned with persistence; the respondent service assembles new session rows, including their protected material. New ORM modules must be imported in `app/models/orm/__init__.py` so Alembic autogeneration sees them. Only constraints SQLAlchemy needs live here; the SQL schema file is the source of truth. Some server defaults (`gen_random_uuid`) are PostgreSQL-only.
**Gaps:** `ResponseBase` has no tables.


### `app/capabilities/jwt.py`: local JWT mechanics
`JWTProfile` signs and verifies the four local token profiles: submission, survey access, survey invitation and permission cache. PyJWT verifies signatures, fixed algorithms, issuer, audience and temporal validity; the shared boundary requires expiry and reconstructs one canonical application payload. Dedicated audiences and separate signing keys distinguish token authorities; `typ` is descriptive, and no extra purpose check is needed. Registered metadata stays inside this boundary. Encryption trusts published definitions and authenticated recovery; key parsers and crypto primitives enforce their own formats, and the save path checks each answer against its looked-up definition once. Access grants are constructed directly from trusted resolution results and converted into typed grants only after signature verification; Auth0 retains its SDK verifier.
Survey access and invitation keys retain their existing HMAC derivation contexts. Invitations expire at the link expiry, or thirty days after issuance when the link has no expiry; respondent resolution also checks current link state. `survey_invitations/welcome.py` owns URL-fragment welcome compression; the survey link service extracts invitation data from ORM rows. Session start checks access-account binding. Submission verification uses configured public keys and returns a typed tuple of protocol, namespace, public key, locator and definitions after validating `SubmissionClaims`; new credentials do not include `nbf`. Permission tokens retain their descriptive `typ`; their dedicated audience establishes scope.

The browser carries authority forward without repeating resolution:

| Request | What the verified credential establishes | What still changes and needs a database operation |
| --- | --- | --- |
| Resolve invitation | Authentic link identity and original assignment | Current active/expiry/use state, publication, visibility, account binding and recognition |
| Start session | The authorized project, survey, pinned version, resolved subject, account binding and single-use decision | Fetch compiled definitions, current active store/key and subject code; atomically consume an assigned link |
| Save snapshot | Write authority for the signed locator, namespace, recipient and authored rules until expiry | Validate the new answers, then conditionally write a newer revision; no core, Auth0 or KMS lookup |
| Complete | The opaque token identifies a session through its stored hash | Current session state, expiry and observed response revision |

Each new request verifies its presented credential. Start uses signed identities directly and fetches only current dependencies, without reconstructing survey/version/subject rows or rechecking their ownership. Account-bound access still compares the current Auth0 user; the JWT alone does not establish which account is presenting it. Link assignment changes invalidate an old invitation at resolution, while an issued access grant remains usable for its short lifetime. Database foreign keys establish same-project relationships and one-hop canonical subjects.

### `app/models/schema/`: shared field types and vocabularies
**Responsibility:** Field types shared by the ORM and API layers, so neither imports from the other.
**Owns:**
- `types.py`: PEP 695 `type` aliases built with `Annotated` and Pydantic constraints (`DatabaseId`, `Email`, `Slug`, `ProjectName`, `SurveyTitle`, `Timestamp`, and so on). Fields that mean the same thing share one type.
- `limits.py`: shared text lengths `SHORT_TEXT` (100), `MEDIUM_TEXT` (255) and `LONG_TEXT` (2,000), survey document limits (`MAX_FIELDS`, key ranges, text lengths), request size and snapshot revision range. Snapshots and compiled definitions have no separate encoded, encrypted or decompressed byte caps.
- `shared_models.py` holds `RevisionText`, the decimal-text snapshot revision shared by requests and responses. Its Pydantic and msgspec constraints share one pattern. Respondent request schemas own the signed-64-bit check (`revision_value`); services trust the validated request.
- `permissions.py`: The shared `PERMISSIONS` catalogue used by API guards, permission seeding, and project ownership setup. The existing API `permission_set.py` re-exports it.
- `enums.py`: `Literal` value sets: those mirroring database CHECK constraints (statuses, visibilities, link types, presentation styles) and the permission names (`PermissionName`, `ProjectPermission`, `SurveyPermission`).
- `responses.py`: the response convention. Every API response is a `msgspec.Struct` named `...Response`; `from_row(Response, source)` builds one by copying fields by name from an ORM object, a row or a row mapping, without validation. Response fields reuse the shared types, so OpenAPI documents them as before. `stored_document(text)` sends a survey document a response only passes on (link and public resolution, session start, version detail) as the JSON text it is stored as, read with `document_json` (`app/models/orm/survey.py`) while the parsed `content` stays deferred with `raiseload`.
- `survey_document/`: authored `definition/` models, shared constrained `types.py`, `answers.py` (typed answer data) and `definitions.py` (trusted compiled answer rules). Compilation belongs to survey publishing; JWT claim compression/encoding belongs to `capabilities/encryption/claims.py`; answer validation belongs to respondent snapshot saves.
- `shared_models.py`: models more than one feature or capability uses: `VersionResponse` (a survey version as drafting and publishing both return it), `SubmissionSnapshot` (a complete answer set at one revision) and `SubmissionModel` (the strict Pydantic base of submission requests and credential claims). Recovery authenticates/decrypts CBOR, then converts it once into the canonical `SubmissionSnapshot` and answer variants; results and exports use those models directly without a separate stored projection or OpenAPI mapping.

**Contract:** Pydantic enforces the constraints when request models validate; responses are not validated on the way out. SQLAlchemy ignores them: every ORM column declares its SQL type explicitly, and there is no `type_annotation_map`. Limits that must hold for every writer also need a database CHECK constraint.
**Consumers:** Every ORM column. `api/guards/permissions/permission_set.py` re-exports the permission `Literal`s.
### `app/database/seed_permissions.py`: explicit catalogue setup
**Responsibility:** Seeds every shared permission name into an existing core schema, preserving existing rows.
**Execution:** `uv run --env-file .env python -m app.database.seed_permissions`. Owns its session, transaction, and engine cleanup. Never called by application startup or feature requests.
**Status:** Written but not executed against a database in the projects slice.

### Fresh database snapshots

Run `just schema` to generate `backend/schema/core.sql` and `backend/schema/response.sql` from the registered ORM models. The core snapshot also seeds the permission catalogue. Infrastructure applies the snapshots to fresh databases. Existing databases require a separate upgrade plan.

### `app/integrations/auth0/management.py`: Auth0 Management API
**Responsibility:** The account operations FlowForm performs on a user's Auth0 identity: profile, email, username, password-change ticket, MFA authenticators, verification email and status, deletion.
**Owns:** `Auth0Management` and `create_auth0_management(settings, http)`, built in `create_app`'s integrations stage. Uses the official SDK's `AsyncAuth0` with `AsyncTokenProvider` (the SDK's `AsyncManagementClient` fetches tokens synchronously, blocking the event loop) over the app's shared HTTP client. No SDK retries: the SDK would wait out a 429's `Retry-After` for up to 60 seconds inside a user's request.
**Errors:** `errors.py` translates every failure: unreachable, 5xx or unreadable → `IdentityProviderUnavailableError` (503); 429 → `IdentityProviderBusyError` (503); our credentials or scopes refused → `AccountManagementMisconfiguredError` (500); 409 → `IdentityConflictError`; a 400 the user's connection cannot support → `AccountChangeUnsupportedError` (422), any other 400 → `AccountChangeRejectedError` (422). Unconfigured operations raise `AccountManagementNotConfiguredError` (503). The exception is `mark_email_verified(user_id, email)`: it mirrors a committed proof only for the same address in Auth0 and logs failures instead. Logs carry status and error code only.
**Configuration:** `FLOWFORM_AUTH0_MGMT_ID` and `FLOWFORM_AUTH0_MGMT_SECRET` (both or neither), and `FLOWFORM_AUTH0_MGMT_DOMAIN` (default: `FLOWFORM_AUTH0_DOMAIN`; set it to the canonical tenant domain when that is a custom domain). See [authentication.md](authentication.md#management-api).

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
**Configuration:** `create_app()` passes `Settings` directly to the configurator and adds its plugins and lifespan to the app's. It configures ordinary stderr logging separately using `FLOWFORM_LOGGING_LEVEL`. `core/app.py` consumes these products without telemetry branching. `FLOWFORM_TRACING_ENABLED` turns telemetry on (default false); service naming, exporters, sampling and limits use standard SDK environment variables. See `.env.example`.
**Request tracing:** Method-only names avoid IDs in span names. Health/metrics paths and send/receive spans are excluded; readiness queries suppress instrumentation. There is no custom route-naming middleware.
**Privacy:** Export is opt-in and has no application sanitization filter. URLs, client addresses, log messages, nested attributes, SQL literals and exception details may contain sensitive data. A privacy policy and reliable sanitization boundary are required before exporting real traffic.
**Consumers:** `core/app.py`. Features use standard Python logging and `trace.get_tracer(__name__)`; the permission guard records `authorization.check`.
**Deployment:** Alloy forwards OTLP logs to Loki and traces to Tempo. Exclude this app from Docker-log collection into Loki to avoid duplicates; Alloy configuration is outside this repository.
**Lifecycle:** One initialization per worker, without another owner of global providers or instrumentors. Shutdown does not reset SDK globals; tests reset trace and logging globals explicitly. The SQLAlchemy instrumentor uses `skip_dep_check=True` because it declares `sqlalchemy < 2.1`; integration tests cover the locked 2.1 release.

---

## Not built yet

| Area | Placeholder | Intended role |
| --- | --- | --- |
| Shared capabilities | `app/capabilities/` | Encryption, token signing, email |
| Shared queries | `app/repositories/` | Queries reused across features (only `users.py` so far) |
| Shared models | `app/models/` | Transport-independent data structures beyond `orm` and `schema` |
| Background workflows | `app/workers/` | Jobs, retries, queue handling |
| Valkey, KMS, SES | `app/integrations/` | Provider clients |

## Drift from `Claude.md`

