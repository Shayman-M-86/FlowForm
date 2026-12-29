# FlowForm post-migration architecture review

**No files changed.** This was a read-only review of the current working tree, including the previous cleanup work. I inspected implementation boundaries, configuration, deployment paths, automation and their consumers. I did not run tests, rebuild images or modify infrastructure.

## Overall assessment

The repository is considerably better organized following the first cleanup. The remaining problems are mostly **duplicated responsibilities, obsolete operational assumptions and incomplete integration between systems**.

The most important finding is that the local development environment is significantly further through the migration than the deployment infrastructure.

I would divide the next cleanup into four areas.

| Area | Assessment | Priority |
|---|---|---|
| Deployment compatibility | Several confirmed incompatibilities | Critical |
| Backend simplification | Significant opportunities to remove redundant runtime machinery | High |
| Frontend integration | Working adapters with substantial remaining duplication | High |
| Tooling and automation | Improved ownership, remaining unnecessary layers | Medium |
| Documentation | Consolidated physically, still inconsistent technically | Medium |
| Repository structure | Mostly settled | Low |

---

# 1. Deployment infrastructure

## 1.1. Obsolete health endpoints — Critical

The API now exposes:

```text
GET /health/live
GET /health/ready
```

Multiple infrastructure components still expect the previous API.

| File | Obsolete reference |
|---|---|
| [Caddyfile](infra/containers/images/caddy/Caddyfile#L61) | `/api/v1/system/health/ready` |
| [Hybrid Caddyfile](infra/containers/runtime/proxmox/hybrid/services/caddy/Caddyfile#L32) | `/api/v1/system/health/ready` |
| [Rehearsal Caddyfile](infra/containers/runtime/proxmox/rehearsal/services/caddy/Caddyfile.proxy#L70) | `/api/v1/system/health/ready` |
| [bootstrap-app.sh](infra/machine-images/definitions/app/host-assets/bin/bootstrap-app.sh#L479) | `/api/v1/system/health` |
| [cmd_verify.sh](infra/deployment/proxmox/scripts/lib/cmd_verify.sh#L124) | `/api/v1/system/health/ready` |
| [cmd_verify.sh](infra/deployment/proxmox/scripts/lib/cmd_verify.sh#L156) | `/api/v1/account/bootstrap-user` |

The last endpoint has also been removed.

**Consequences**

- Caddy can consider a healthy backend unavailable.
- App host initialization can fail its readiness check.
- Rehearsal verification targets endpoints that no longer exist.
- The authentication verification no longer reliably exercises authentication.

**Recommendation:** Update all consumers together and add an infrastructure contract test that checks their paths against `backend/openapi.yaml`.

## 1.2. Invitation token redaction — Critical

All three Caddy configurations still redact this pattern:

```text
/api/v1/account/invitations/resolve/{token}
```

The current application uses:

```text
/account/invitations/resolve/{token}
```

The existing expression therefore does not cover the current invitation URLs.

This creates a risk of invitation credentials being retained in proxy access logs.

**Recommendation:** Fix the redaction rules immediately and consolidate the shared proxy configuration so this behaviour cannot drift independently across environments.

## 1.3. AWS database authentication — Critical

There is a fundamental disagreement between the migrated API and the AWS infrastructure.

The AWS deployment expects IAM database authentication. The migrated API explicitly implements password-based PostgreSQL connections.

Relevant files:

- [backend/app/core/settings.py](backend/app/core/settings.py#L47)
- [backend/app/database/native.py](backend/app/database/native.py)
- [backend/app/database/config.py](backend/app/database/config.py)
- [test_operational_contracts.py](backend/tests/test_operational_contracts.py#L29)
- [database_stack.py](infra/deployment/aws/cdk/flowform_infra/stacks/database_stack.py)
- [AWS app Compose](infra/containers/runtime/aws/common/compose/app.yml)
- [bootstrap-app.sh](infra/machine-images/definitions/app/host-assets/bin/bootstrap-app.sh)

The backend test even explicitly verifies that a cloud token callback does not override password authentication.

The infrastructure supplies database hosts, usernames and authentication modes, while the backend requires a complete connection URL or password.

**Recommendation:** Make an explicit decision about production database authentication before further deployment work. I would retain IAM for AWS and implement it at the database connection boundary, while preserving local password authentication.

Avoid maintaining two separate implementations across the database libraries. That connects directly to section 2 below.

## 1.4. Runtime configuration and secrets — Critical

This remains the largest unfinished migration concern.

| Configuration | Current situation |
|---|---|
| Permission signing secret | Required by the API, absent from the AWS Compose secret list |
| Submission signing private key | Generated locally, missing from the deployed configuration |
| Submission verification keys | Same issue |
| Submission environment | Defaults to development unless configured |
| Linkage KMS key | Infrastructure still describes a legacy secret ARN |
| Application secret key | Still provisioned despite being obsolete |
| Auth0 client configuration | Contains obsolete settings |
| OTEL configuration | Legacy tracing names remain in infrastructure |
| Database authentication | Infrastructure and API disagree |

Primary locations:

- [runtime-parameters.json](infra/contracts/runtime-parameters.json)
- [AWS app Compose](infra/containers/runtime/aws/common/compose/app.yml)
- [bootstrap-app.sh](infra/machine-images/definitions/app/host-assets/bin/bootstrap-app.sh)
- [runtime_config.py](backend/scripts/runtime_config.py)
- [validate_config.py](backend/scripts/validate_config.py)
- [settings.py](backend/app/core/settings.py)

`runtime_config.py` is essentially a transition utility. It translates some legacy names, removes obsolete settings and refuses invalid linkage configuration.

I found no deployment integration that automatically applies it.

**Recommendation:**

1. Update the infrastructure contract to emit the actual API settings.
2. Reconcile CDK, SSM, Secrets Manager and Proxmox provisioning.
3. Validate the resulting environment against the actual backend settings.
4. Delete `runtime_config.py` and its translation-specific tests once consumers have migrated.

There should be one maintained runtime configuration contract.

## 1.5. KMS configuration validation is inconsistent

[Local startup](scripts/dev/start-dev-stack.sh#L81) checks that survey and linkage KMS keys are present and distinct.

[Backend settings](backend/app/core/settings.py#L158) check that both keys are supplied together, but do not enforce distinct values.

That means a configuration rejected by the development script can pass application settings validation.

**Recommendation:** Put the key-pair invariant in the backend settings. Infrastructure should provision distinct keys and verify their resource identity. Local scripts should concentrate on locating and preparing configuration.

## 1.6. Observability integration remains incomplete

Relevant files:

- [observability.py](backend/app/integrations/observability.py)
- [factory_functions.py](backend/app/core/factory_functions.py)
- [app.alloy](infra/containers/images/alloy/config/app.alloy)
- [proxy.alloy](infra/containers/images/alloy/config/proxy.alloy)
- [runtime-parameters.json](infra/contracts/runtime-parameters.json)

The backend configures OTLP exporters for traces, metrics and logs. The app Alloy OTLP receiver is configured to forward traces, while container logs travel separately through Docker and Loki.

There are several concerns:

- Legacy tracing variable names.
- No matching OTLP metrics and logs forwarding in the inspected app receiver.
- SQLAlchemy instrumentation despite business queries using asyncpg.
- Logging configuration and comments that still describe previous backend behaviour.

**Recommendation:** Define the actual signal paths and remove unused exporters or configure their receivers. Verify log correlation, trace propagation and database instrumentation end to end.

---

# 2. Backend architecture and unnecessary complexity

This is where I see the largest opportunity to reduce application code.

The backend itself is reasonably well bounded. I counted approximately **11,604 lines across 188 Python application files**. The largest individual application file is approximately 252 lines.

I would avoid a general-purpose rewrite or arbitrary file-size reduction. The architectural duplication is more important.

## 2.1. Two database runtime systems — Highest simplification priority

[app.py](backend/app/core/app.py#L82) currently initializes:

```text
Core SQLAlchemy engine
Response SQLAlchemy engine
Core asyncpg pool
Response asyncpg pool
```

The application consequently maintains four database connection mechanisms per worker across its two databases.

The feature-level usage is particularly revealing.

| Concern | Implementation |
|---|---|
| Project operations | asyncpg |
| Survey operations | asyncpg |
| Account operations | asyncpg |
| Respondent operations | asyncpg |
| Submission operations | asyncpg |
| Subject operations | asyncpg |
| Readiness checks | SQLAlchemy |
| Explicit permission seeding | SQLAlchemy |
| Schema generation | SQLAlchemy metadata |
| Database telemetry | SQLAlchemy instrumentation |

The only feature-level SQLAlchemy session usage I found was health checking.

Relevant files:

- [database/config.py](backend/app/database/config.py)
- [database/native.py](backend/app/database/native.py)
- [database/sessions.py](backend/app/database/sessions.py)
- [database/seed_permissions.py](backend/app/database/seed_permissions.py)
- [features/health/routes.py](backend/app/features/health/routes.py)
- [features/health/service.py](backend/app/features/health/service.py)
- [core/app.py](backend/app/core/app.py)
- [integrations/observability.py](backend/app/integrations/observability.py)

### Recommended architecture

```text
SQLAlchemy ORM metadata
    └── Schema generation and supporting tests

asyncpg
    ├── Application queries
    ├── Transactions
    ├── Readiness
    ├── Operational database commands
    └── Connection authentication and TLS
```

This could eliminate or substantially reduce:

- Advanced Alchemy runtime integration.
- SQLAlchemy application session dependencies.
- The SQLAlchemy Litestar plugin.
- Duplicate engine lifecycle management.
- Duplicate connection configuration.
- SQLAlchemy-specific runtime exception handling.
- SQLAlchemy-specific production instrumentation.

Keep SQLAlchemy metadata for the schema generator. It is doing useful work there.

The readiness check would also start exercising the same database infrastructure used by real application requests.

Existing SQLite-backed tests, observability tests and performance instrumentation would need deliberate adjustments.

## 2.2. Permission seeding has overlapping implementations

Current locations:

- [export_schema.py](backend/scripts/export_schema.py)
- [core.sql](backend/schema/core.sql)
- [seed_permissions.py](backend/app/database/seed_permissions.py)
- [seed-permissions.sh](backend/scripts/seed-permissions.sh)
- [Backend Dockerfile](infra/containers/images/backend/Dockerfile#L44)

The generated core schema already includes permission catalogue inserts.

There is also a dedicated Python command, a shell wrapper and an image copy for explicitly inserting missing permissions.

The explicit command still has potential value for existing databases when a new permission is introduced.

**Recommendation:**

- Delete `seed-permissions.sh`.
- Decide whether existing-database permission synchronization is a supported operation.
- If retained, implement the operation using the normal database infrastructure and invoke its Python module directly.
- Keep fresh installation seeding in the generated schema.

## 2.3. Dependency injection uses unnecessary introspection

[factory_functions.py](backend/app/core/factory_functions.py#L80) contains `provide_services()`.

It uses:

```python
inspect.currentframe()
frame.f_back.f_locals
```

This verifies that the local variable name in `create_app()` matches a manually specified `dependency_key` on each service.

Approximately ten service classes carry these declarations.

Related file:

- [app/api/services.py](backend/app/api/services.py)

This creates several representations of the same dependency identity:

1. The variable in `create_app()`.
2. The service class's `dependency_key`.
3. The route parameter.
4. The generated Litestar dependency mapping.

**Recommendation:** Replace frame inspection with explicit dependency registration using ordinary Python arguments or a small declarative mapping.

The composition root should be understandable without knowing how Python stack frames work.

## 2.4. Unused email worker abstraction

[backend/app/capabilities/email/worker.py](backend/app/capabilities/email/worker.py)

This file explicitly describes itself as a scaffold for a worker runtime that does not yet exist.

Its implementation wraps an existing context manager:

```python
async with email.connected():
    yield email
```

It also requires an unused-code FlowCheck exemption.

**Recommendation:** Delete it. The existing email service already provides the required lifecycle functionality.

## 2.5. Database error handling carries both driver models

[database/integrity.py](backend/app/database/integrity.py) currently understands:

- SQLAlchemy `IntegrityError`.
- asyncpg `IntegrityConstraintViolationError`.

If the runtime SQLAlchemy machinery is retired, this module can be simplified to handle native PostgreSQL errors.

Keep the repository-specific constraint mappings. They communicate meaningful business behaviour and prevent database details from leaking into application responses.

## 2.6. Review service and repository forwarding functions

Examples:

- [subjects/service.py](backend/app/features/subjects/service.py)
- [projects/services/roles.py](backend/app/features/projects/services/roles.py)
- [projects/repositories/roles.py](backend/app/features/projects/repositories/roles.py)

There are service functions whose complete implementation is effectively:

```python
return await repository.list_something(...)
```

Others assign a result to a variable only to immediately return it.

These are individually small, but the repeated pattern creates additional navigation and maintenance overhead.

I would review them using the following criteria.

| Service responsibility | Retain? |
|---|---|
| Owns a transaction | Yes |
| Applies business rules | Yes |
| Coordinates multiple repositories | Yes |
| Converts database outcomes into domain errors | Yes |
| Constructs a meaningful response | Yes |
| Exclusively forwards unchanged arguments and results | Review |
| Exists only to satisfy a structural convention | Review |

FlowCheck's architecture rules should be reviewed alongside this. Otherwise, the tooling may force unnecessary forwarding functions back into the application.

## 2.7. Reconsider the location of cleanup worker code

The scheduled cleanup implementation currently spans:

- [app/core/submission_cleanup.py](backend/app/core/submission_cleanup.py)
- [app/workers/submission_cleanup.py](backend/app/workers/submission_cleanup.py)
- `infra/machine-images/definitions/app/host-assets/systemd/`

The systemd ownership is appropriate.

The two Python modules separate application initialization from worker behaviour, which is sensible. However, a worker entry point in `core/` and its implementation in `workers/` introduces unnecessary navigation.

I would consider consolidating the Python entry point and worker implementation under `app/workers/` while retaining separate functions for resource initialization and batch processing.

This is a lower-priority change.

---

# 3. Database schema ownership

## 3.1. A third schema representation remains

The repository currently maintains:

| Artifact | Responsibility |
|---|---|
| `backend/app/models/orm/*.py` | Authoritative model definitions |
| `backend/schema/*.sql` | Generated installation snapshots |
| [SCHEMA.md](backend/app/models/orm/SCHEMA.md) | Manually maintained schema representation |

`SCHEMA.md` contains 333 lines of manually described tables, columns, constraints and relationships.

It explicitly instructs developers to update it when models change.

That is avoidable maintenance.

**Recommendation:** Delete the manual schema map or generate it from the existing metadata if it has genuine value for documentation.

## 3.2. Fresh installation and existing database updates remain separate concerns

The current schema export and bootstrap approach is appropriate for fresh installations.

The unanswered question is how an existing deployed database receives future changes.

Before introducing another migration framework, explicitly decide whether the project currently supports:

- Disposable databases only.
- Fresh installations with deliberate rebuilds.
- Persistent deployed databases requiring upgrades.

If the first two remain the intended model, keep the current generated snapshots. Avoid reintroducing migration machinery prematurely.

## 3.3. Deployment bootstrap duplication

Database setup is spread across:

```text
infra/database/init/
infra/deployment/aws/scripts/bootstrap-database.sh
infra/deployment/aws/cdk/
infra/containers/runtime/proxmox/
backend/schema/
```

Some separation is necessary because local PostgreSQL initialization and AWS-managed database provisioning operate differently.

The shared responsibility should be limited to:

- Schema definition.
- Database ownership and roles.
- Required application privileges.
- Permission catalogue.
- Verification expectations.

Environment-specific code should handle connectivity, credentials and execution.

I would avoid making each environment independently define what a correctly initialized FlowForm database looks like.

---

# 4. Frontend migration

This area needs a dedicated cleanup pass. There is more migration-related complexity here than the first inventory identified.

## 4.1. Three representations of the survey model

Relevant files:

- [document.ts](frontend/apps/studio-app/src/survey/document.ts)
- [survey model](frontend/apps/studio-app/src/survey/model/survey.ts)
- [legacy-builder-schemas.yaml](frontend/packages/schema/legacy-builder-schemas.yaml)
- [generate-types.mjs](frontend/scripts/generate-types.mjs)
- [Generated API schema](frontend/apps/studio-app/src/api/generated/schema.ts)
- `backend/app/models/schema/survey_document/`

The frontend maintains a legacy builder schema, an editable Studio representation and the current API document contract.

The legacy schema alone is **816 lines**. The generation script is **539 lines**.

`document.ts` then translates between representations, including:

- Field identifiers.
- Numeric keys.
- Choice identifiers.
- Validation constraints.
- Conditional visibility.
- Interaction types.
- Presentation names.
- Workflow rules.
- Submission answer shapes.

This is substantial permanent maintenance if left unresolved.

There are also explicit limitations. The adapter rejects images and conditional expressions that the editor cannot represent.

**Recommendation:** Move toward one shared authored survey document contract. Keep editor-only state separate, including selection, drag state and transient identifiers.

Do not delete the legacy schema until builder imports, existing editing behaviour and document round trips have been reconciled.

## 4.2. Survey access UI is significantly oversized

[SurveyAccessTab.tsx](frontend/apps/studio-app/src/pages/SurveyWorkspaceTabPages/SurveyAccessTab.tsx) is approximately **1,583 lines**.

It handles:

- Link creation.
- Link status.
- Link retrieval and copying.
- Link activation and deletion.
- Members.
- Roles.
- Effective permission previews.
- Permission presentation.
- Multiple modal workflows.
- Survey access summaries.

These concerns already have natural boundaries.

I would separate them into three or four substantial components, retaining the existing scoped API hooks.

```text
survey-access/
    SurveyAccessTab.tsx
    SurveyLinks.tsx
    SurveyMembers.tsx
    SurveyRoles.tsx
```

Avoid creating a separate file for every button, handler and modal.

## 4.3. Respondent behaviour depends on English error messages

[RespondPage.tsx](frontend/apps/studio-app/src/pages/RespondPage.tsx#L35) determines whether account association is required by checking:

```typescript
error.detail.includes('Associate your account')
```

The message comes from [respondent/errors.py](backend/app/features/respondent/errors.py#L38).

Changing the wording of the backend error could therefore break the login and association flow.

**Recommendation:** Introduce a stable problem identifier for errors that require a particular frontend action. The frontend should use that identifier and keep `detail` for human-readable explanations.

This does not require a new error framework. The existing Problem Details implementation can support it.

## 4.4. Respondent save and completion handling

[RespondPage.tsx](frontend/apps/studio-app/src/pages/RespondPage.tsx) also owns:

- Link resolution.
- Authentication retry.
- Account association.
- Session creation.
- Snapshot sequencing.
- Answer persistence.
- Completion.
- Error recovery.

One concrete issue is the retry button. A failed completion displays a retry action that invokes `persist(false)`, which retries saving without explicitly retrying completion.

I would review the save and completion state machine separately from the page rendering.

Keep the existing sequential request behaviour unless testing establishes that it can safely change.

## 4.5. API client duplication

Relevant files:

- [client.ts](frontend/apps/studio-app/src/api/client.ts)
- [respondentClient.ts](frontend/apps/studio-app/src/api/respondentClient.ts)
- [browserTracing.ts](frontend/apps/studio-app/src/api/browserTracing.ts)

These independently reference API base configuration and client construction.

Centralizing the API base URL and common transport behaviour is sensible.

However, the distinction between authenticated Studio requests, authenticated respondent requests and anonymous respondent requests is important. Preserve those explicit boundaries.

## 4.6. Development UI pages live in the application router

Files:

- [UITestPage.tsx](frontend/apps/studio-app/src/pages/UITestPage.tsx)
- [UITestPage2.tsx](frontend/apps/studio-app/src/pages/UITestPage2.tsx)
- `src/routes/_studio/ui-test/`
- `src/routes/_studio/ui-test-2/`

The first page alone is approximately 1,471 lines.

Both have registered Studio routes. I did not establish whether the production build excludes them elsewhere.

**Recommendation:** Decide whether these are still useful. Remove obsolete demonstrations or give retained component demonstrations a development-only home near `frontend/packages/ui/`.

---

# 5. Scripts and command ownership

The first cleanup made a substantial improvement here. There are now relatively few root automation scripts.

## 5.1. OpenAPI generation has too many orchestration layers

Current flow:

```text
just contracts
    └── scripts/ci/check-openapi-contracts.sh
          └── scripts/ci/sync-openapi.sh --check
                ├── pnpm openapi:check
                │     ├── pnpm openapi:export
                │     └── openapi-typescript
                ├── redocly
                ├── pnpm generate:types
                └── git diff
```

Additional commands exist in:

- [justfile](justfile)
- [backend/scripts/run-checks.sh](backend/scripts/run-checks.sh)
- [frontend/package.json](frontend/package.json)
- [Studio package.json](frontend/apps/studio-app/package.json)
- [pre-commit](.githooks/pre-commit)
- [ci.yml](.github/workflows/ci.yml)

The most obvious removal candidate is [check-openapi-contracts.sh](scripts/ci/check-openapi-contracts.sh).

It is a 65-line wrapper around a 49-line implementation, primarily capturing logs and interpreting error strings.

**Recommendation:** Consolidate into one cross-project contract command with generation and check modes.

A suitable public interface would be:

```bash
just generate
just contracts
```

Keep the actual Python and TypeScript generators with their respective owners.

## 5.2. The pre-commit contract check writes files

The Git hook describes the contract check as read-only.

However, `sync-openapi.sh --check` executes the frontend generator, which calls `writeFileSync()` before comparing the result with Git.

This has two undesirable characteristics:

- A check can modify the working tree.
- The check compares working-tree changes rather than reliably validating the staged contents.

This is particularly inconsistent with the FlowCheck portion of the same hook, which deliberately handles staged changes.

**Recommendation:** Implement a genuinely read-only generation check by comparing rendered output in memory or generating into temporary locations.

## 5.3. Two different meanings of contracts

Currently:

```bash
just check contracts
just contracts
```

These perform different checks.

The first validates the OpenAPI specification and database snapshots. The second validates OpenAPI and generated frontend artifacts.

Both are useful, but the naming is unclear.

**Recommendation:** Give every responsibility one obvious command.

| Proposed command | Responsibility |
|---|---|
| `just check` | Backend code quality |
| `just test` | Backend integration and unit tests |
| `just contracts` | API and frontend contract consistency |
| `just schema` | Generate database snapshots |
| `just schema-check` | Validate committed snapshots |
| `just security` | Security checks |
| `just profile-api` | Performance tooling |

## 5.4. Backend test wrapper retains obsolete options

[run-tests.sh](backend/scripts/run-tests.sh) still handles flags belonging to the retired Docker test runner.

These include:

```text
--clean-rebuild
--live-external
--logs
--log-tail
```

Its remaining functionality is mostly argument translation.

`test-local-api.sh` already owns PostgreSQL lifecycle management.

**Recommendation:** Remove the obsolete compatibility handling. Consider calling pytest directly from the local test runner and exposing compact output through normal pytest arguments.

## 5.5. Development startup still contains application configuration logic

[start-dev-stack.sh](scripts/dev/start-dev-stack.sh) contains embedded Python that parses rendered Compose configuration and validates application settings.

[fetch-dev-secrets.sh](scripts/secrets/fetch-dev-secrets.sh) contains embedded Python, secret retrieval, local database password generation, signing material provisioning and filesystem handling.

Some of this is necessary. In particular, retain:

- Destructive reset confirmation.
- Secret file permissions.
- Temporary memory-backed secret storage.
- Existing credential preservation.
- Compose readiness checks.

The simplification opportunity is to move application-specific validation into the application settings and keep the shell responsible for orchestration.

## 5.6. Small tooling scripts

| File | Recommendation |
|---|---|
| [count_lines.sh](tools/scripts/count_lines.sh) | Review for deletion. Git-aware counting tools may already cover this. |
| [lint-md.sh](tools/scripts/lint-md.sh) | Review whether Docsys and existing Markdown checks already cover the desired rules. |
| [run_backend_security.sh](backend/scripts/run_backend_security.sh) | Retain if it provides meaningful security orchestration. |
| [healthcheck.py](backend/scripts/healthcheck.py) | Retain. It provides a dependency-free image probe. |
| [start.sh](backend/scripts/start.sh) | Retain while it owns configurable Uvicorn startup. |
| [generate_signing_keys.py](backend/scripts/generate_signing_keys.py) | Retain. The backend owns its signing formats. |
| [runtime_config.py](backend/scripts/runtime_config.py) | Delete following deployment configuration migration. |
| [validate_config.py](backend/scripts/validate_config.py) | Retain as an actual deployment validation command or remove if it remains unused. |

---

# 6. CI and verification

## 6.1. FlowCheck is absent from CI

The current CI workflow runs:

```bash
bash scripts/run-checks.sh lint types
```

The architecture gate exists locally but is not invoked by this command.

The Git hook runs:

```bash
just flowcheck diff --staged --providers none
```

Therefore the hook and CI do not collectively enforce the full architecture gate.

**Recommendation:** Decide which checks are authoritative. If FlowCheck is intended to enforce the architecture, CI should run an appropriate gate with the required Git history.

## 6.2. Tooling tests have inconsistent CI coverage

I found CI execution for:

- Backend tests.
- Native cache Python tests.
- API performance tooling tests.
- Auth0 Action tests.
- Documentation tooling.
- Frontend tests.
- CDK validation.

I did not find corresponding CI execution for:

- FlowCheck's Python test suite.
- FlowCheck VS Code extension tests.
- Native Rust tests.
- The existing container invariant shell tests.

These are sizable components with their own implementation behaviour.

**Recommendation:** Use scoped path filters so they run when relevant, without making every application change execute every tooling suite.

## 6.3. CI job ownership is becoming blurred

The backend lint job now also runs cache distribution tests, performance tooling tests and Auth0 Action tests.

This works, but the job name and responsibility are increasingly inaccurate.

I would group verification by ownership and execution requirements:

```text
backend-quality
backend-tests
contracts
frontend
infrastructure
tooling
documentation
```

Avoid creating a separate CI job for every small script. Group related checks where setup is shared.

## 6.4. Native package verification has one remaining gap

The previous cleanup added verification that the wheel:

- Matches the expected version.
- Matches the supported platform filename.
- Matches the backend lockfile digest.
- Imports and passes Python tests.

That does not establish that the committed binary was built from the current Rust source.

A Rust source change without a wheel rebuild can still pass those checks if the old binary remains compatible with the tests.

**Recommendation:** Add a source-change verification rule or rebuild and test on native package changes.

Also reconsider the package-local `uv.lock`. It has a legitimate standalone development purpose, but if nobody actually develops the package independently, the backend environment may be sufficient for its Python tests.

---

# 7. Performance tooling

The move to `tools/api-performance/` was appropriate.

There are still multiple performance-testing systems.

| Location | Responsibility |
|---|---|
| [test_api_latency.py](backend/tests/test_api_latency.py) | Opt-in application lifecycle benchmark |
| [latency_support.py](backend/tests/latency_support.py) | HTTP server and database benchmark support |
| [tools/api-performance](tools/api-performance/) | Docker load generation, profiling and analysis |
| [test_api_performance.py](tools/api-performance/test_api_performance.py) | Performance tooling correctness |
| Various documentation pages | Historical measurements and methodology |

The Docker performance tool contains approximately **1,818 Python lines**, including its tests.

The largest file is [runner.py](tools/api-performance/api_performance/runner.py), which implements nearly all benchmark orchestration in `run_benchmark()`.

That function handles:

- Build preparation.
- Artifact directories.
- Docker networking.
- PostgreSQL initialization.
- Image building.
- API startup.
- Client execution.
- Profiling.
- Monitoring.
- Verification.
- Cleanup.

**Recommendation:**

- Move the standalone latency benchmark alongside the performance tools if it is used exclusively for performance investigation.
- Keep ordinary database query-count regression tests with the backend.
- Separate benchmark environment preparation, execution and teardown where it removes duplicated lifecycle handling.
- Avoid introducing a benchmark framework or hierarchy of runner classes.

The benchmark data should continue to represent real application behaviour.

---

# 8. Documentation and developer tooling

## 8.1. Generated API documentation is still describing Flask

This is a confirmed stale generator.

[generate-reference-docs.py](tools/docs/generate-reference-docs.py#L95) searches for Flask `.route()` decorators under:

```text
backend/app/api/v1/
```

The generated [API routes reference](docs/project-knowledge/reference/generated/api-routes.md) still contains routes pointing at removed Flask files.

The current Litestar application already exports its routes in OpenAPI.

**Recommendation:** Generate the API reference from `backend/openapi.yaml` or remove this generated page if it duplicates the OpenAPI documentation without adding useful information.

Maintaining another route-discovery implementation is unnecessary.

## 8.2. The development MCP server still expects Flask conventions

[flowform_dev.py](tools/mcp/flowform_dev.py) defaults to:

```text
http://localhost:5000/openapi.json
```

The backend guide documents:

```text
/schema/openapi.json
```

The server also:

- Recommends `uv run flask run` when startup fails.
- Filters internal paths using `/api/v1/health`.
- Filters authentication paths using `/api/v1/auth`.

These assumptions need updating.

The MCP launcher is also referenced using an absolute personal checkout path in:

- [.mcp.json](.mcp.json)
- [.codex/config.toml](.codex/config.toml)

The existing documentation MCP launcher already uses a relative path.

**Recommendation:** Normalize both integrations and consider reading the committed OpenAPI specification for offline discovery.

## 8.3. Agent instructions still teach the old architecture

Examples include:

- [frontend-api-modules.md](.claude/rules/frontend-api-modules.md)
- [Studio AGENTS.md](frontend/apps/studio-app/AGENTS.md)
- [Studio CLAUDE.md](frontend/apps/studio-app/CLAUDE.md)
- [Frontend Claude API skill](frontend/.claude/skills/wire-api/SKILL.md)
- [Frontend Codex API skill](frontend/.codex/skills/wire-api/SKILL.md)
- [SQL integrity skill](.claude/skills/integrity-rules-and-sql-constraints/SKILL.md)
- [HOOKS.md](frontend/apps/studio-app/src/api/hooks/HOOKS.md)
- [Query-Flow.md](frontend/apps/studio-app/src/lib/query/Query-Flow.md)

These contain removed endpoint prefixes, previous API locations or obsolete database schema paths.

This is especially important because outdated instructions can cause future AI-assisted changes to reintroduce old conventions.

**Recommendation:** Consolidate duplicated agent guidance where possible and update active instructions before spending time correcting historical records.

## 8.4. FlowCheck retains migration-specific assumptions

[architecture.py](tools/flowcheck/src/flowcheck/architecture.py#L54) still registers:

```python
"app.database.migrations.env"
```

That module was removed during the database cleanup.

There are also stale launcher and Pyright references in [backend/pyproject.toml](backend/pyproject.toml).

I would review FlowCheck's architectural model against:

- Current database usage.
- Current worker entry points.
- Service forwarding requirements.
- Current dependency injection.
- Remaining technical exemptions.

The objective should be that FlowCheck describes the architecture we actually want to maintain.

## 8.5. Documentation consolidation remains unfinished

The initial cleanup correctly moved the backend documents into Docsys.

However, the unchecked editorial items in [CLEANUP_PLAN.md](CLEANUP_PLAN.md) remain relevant.

I would prioritize:

1. Current API routes and authentication.
2. Database ownership and deployment.
3. Backend architecture and dependency conventions.
4. Survey access and submission behaviour.
5. Operational configuration.
6. Performance and historical research.

Generating a valid documentation index does not establish that the underlying content is current.

---

# 9. Infrastructure implementation size

The infrastructure is the largest remaining concentration of procedural automation.

Some notable files:

| File | Approximate lines |
|---|---:|
| [bootstrap-app.sh](infra/machine-images/definitions/app/host-assets/bin/bootstrap-app.sh) | 544 |
| [publish-staging-images.sh](infra/deployment/aws/scripts/publish-staging-images.sh) | 477 |
| [proxmox-source.sh](infra/machine-images/tooling/lib/actions/proxmox-source.sh) | 454 |
| [rehearsal-secrets.sh](infra/deployment/proxmox/scripts/lib/rehearsal-secrets.sh) | 450 |
| [bootstrap-database.sh](infra/deployment/aws/scripts/bootstrap-database.sh) | 432 |
| [build_edge_routing.py](infra/deployment/grafana/build_edge_routing.py) | 408 |
| [bootstrap-common.sh](infra/machine-images/shared/host-assets/bin/bootstrap-common.sh) | 404 |

These sizes are review indicators. I would not assume every large infrastructure script is unnecessarily complicated.

The biggest opportunities appear to be repeated configuration interpretation and duplicated environment-specific behaviour.

### Areas to investigate

- Environment rendering and validation.
- Secret materialization.
- Database authentication selection.
- Shared Caddy behaviour.
- Application readiness verification.
- Image manifest interpretation.
- AWS versus rehearsal service configuration.
- Repeated shell implementations of JSON processing.

Where substantial configuration transformation is required, a small testable Python implementation may be clearer than hundreds of lines of shell and embedded `jq`, `sed`, `awk` and Python expressions.

Keep shell where it primarily coordinates external commands.

---

# 10. Recommended repository ownership

I would largely retain the current top-level structure.

```text
FlowForm/
├── backend/
│   ├── app/                  Application and runtime behaviour
│   ├── packages/
│   │   └── flowform-cache/   Native runtime dependency
│   ├── schema/               Generated SQL installation snapshots
│   ├── scripts/              Backend-specific operational commands
│   └── tests/                Application regression tests
│
├── frontend/
│   ├── apps/
│   ├── packages/
│   └── scripts/              Frontend-specific generation
│
├── infra/
│   ├── auth0/
│   ├── containers/
│   ├── contracts/
│   ├── database/
│   ├── deployment/
│   ├── env/
│   ├── machine-images/
│   └── tests/
│
├── scripts/
│   ├── ci/                   Cross-project verification
│   ├── dev/                  Local environment orchestration
│   └── secrets/              Development secret preparation
│
├── tools/
│   ├── api-performance/
│   ├── docs/
│   ├── flowcheck/
│   ├── flowcheck-vscode/
│   └── mcp/
│
├── docs/
│   ├── project-knowledge/
│   └── development-workspace/
│
└── justfile
```

The important principle is that **Just provides the command interface, while implementations remain with their owners**.

I would avoid introducing another top-level directory or a generic shared automation package.

---

# 11. Specific deletion and simplification candidates

## Immediate candidates

| File or implementation | Proposed action |
|---|---|
| `backend/app/capabilities/email/worker.py` | Delete unused scaffold |
| `backend/scripts/seed-permissions.sh` | Delete wrapper |
| `scripts/ci/check-openapi-contracts.sh` | Merge into contract implementation |
| `backend/scripts/run-tests.sh` | Remove obsolete argument handling or entire wrapper |
| `backend/app/models/orm/SCHEMA.md` | Delete or generate |
| Flask route scanner in `generate-reference-docs.py` | Replace with OpenAPI input |
| `app.database.migrations.env` FlowCheck entry | Remove |
| Obsolete CDK backend lint exceptions | Remove |
| Obsolete Flask startup guidance | Remove |
| Personal absolute MCP paths | Replace with relative paths |
| `tools/scripts/count_lines.sh` | Review for deletion |
| `tools/scripts/lint-md.sh` | Review for deletion |

## Conditional candidates

These need their consumers migrated first.

| File or implementation | Dependency |
|---|---|
| `backend/scripts/runtime_config.py` | Deployment configuration migration |
| `backend/app/database/sessions.py` | Health check migration |
| SQLAlchemy engine lifecycle | Native readiness and test migration |
| Advanced Alchemy integration | Runtime database consolidation |
| SQLAlchemy telemetry instrumentation | Native database observability |
| SQLAlchemy integrity exception support | Runtime database consolidation |
| `backend/app/api/services.py` | Dependency registration simplification |
| `legacy-builder-schemas.yaml` | Builder model migration |
| `test_api_latency.py` | Performance tooling consolidation |
| `latency_support.py` | Performance tooling consolidation |
| UI demonstration pages | Decision on development UI requirements |

---

# 12. Proposed next cleanup sequence

I would continue the existing cleanup plan with the following sections.

| # | Task | Priority |
|---:|---|---|
| 12 | Correct proxy health routes, invitation redaction and deployment verification | Critical |
| 13 | Reconcile AWS and Proxmox runtime settings, secrets and database authentication | Critical |
| 14 | Consolidate database runtime access around asyncpg | High |
| 15 | Simplify observability and align Alloy integration | High |
| 16 | Simplify dependency injection, service forwarding and unused abstractions | High |
| 17 | Consolidate contract generation and make checks read-only | High |
| 18 | Remove redundant backend commands and schema representations | Medium |
| 19 | Reconcile CI coverage and tooling ownership | Medium |
| 20 | Consolidate survey document contracts and builder representations | High |
| 21 | Simplify respondent state handling and structured error contracts | High |
| 22 | Separate oversized frontend responsibilities and development pages | Medium |
| 23 | Consolidate performance tooling and benchmark infrastructure | Medium |
| 24 | Review infrastructure automation duplication | Medium |
| 25 | Correct MCP, FlowCheck, agent instructions and generated documentation | Medium |
| 26 | Complete documentation reconciliation and retire migration artifacts | Medium |

## Final assessment

The three changes I believe would deliver the greatest long-term reduction in maintenance are:

1. **Remove SQLAlchemy from the normal application database runtime**, retaining its metadata and schema-generation responsibilities.
2. **Eliminate legacy deployment configuration translation** by making infrastructure produce the current backend contract directly.
3. **Converge the frontend survey builder and API document representations** so that fewer transformations are required throughout editing, publishing and responding.

The initial cleanup addressed where things live. The next cleanup should concentrate on whether each responsibility needs to exist, how many implementations of it are maintained, and which component should own it.

I have left the repository and the cleanup plan unchanged.