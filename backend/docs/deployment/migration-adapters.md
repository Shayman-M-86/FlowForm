# Preparing the API for the FlowForm repository

This repository supplies the application and its operational entry points.
FlowForm owns host bootstrap, Compose topology, CDK/SSM resources, proxy routing,
and the frontend. The commands below do not
automatically deploy infrastructure or alter Auth0.

The selected integration base is FlowForm's `codex/reconcile-branches` branch.
Test-suite supplies the intended portable frontend; this repository owns the
production contracts. No work from `feature` is being imported. The backend
is a fresh start: existing-database upgrades, old-link compatibility and session
resume are outside the current integration target.

## Runtime and database connections

The production Dockerfile targets Python 3.15 on Linux x86-64, matching the
bundled cache wheel. It serves ASGI on port 5000 with two workers by default.
`HOST`, `PORT`, and `WEB_CONCURRENCY` configure `scripts/start.sh`. Override the
health probe URL when changing the port. The API uses System V shared memory
for its key cache; workers share the container IPC namespace and no cache
directory or writable `/dev/shm` mount is required. The cleanup worker does not
open the key cache. Other platforms need a separately built native wheel.

Configure ordinary PostgreSQL connections independently for each database:

```dotenv
DATABASE_CORE_HOST=your-database-host
DATABASE_CORE_PORT=5432
DATABASE_CORE_NAME=flowform_core
DATABASE_CORE_APP_USER=flowform_core_app
DATABASE_CORE_APP_PASSWORD=your-password
DATABASE_CORE_SSL_MODE=verify-full
# DATABASE_CORE_SSL_CA_FILE=/path/to/your-database-ca.pem
```

Use equivalent `DATABASE_RESPONSE_*` settings, or supply full
`postgresql+asyncpg://user:password@hostname/database` URLs. The API,
permission seeding, and cleanup share the same generic engine configuration.
`SSL_MODE=verify-full` verifies certificates and hostnames using system trust
or the explicitly configured CA file. `SSL_MODE=disable` is available for
local PostgreSQL. No database-specific cloud client or certificate is needed.
AWS roles and the SDK credential chain remain available to KMS, email and
other AWS actions independently of database authentication.

## Fresh database installation

The former versioned migration directories have been removed. Do not use the
retained `scripts/migrate.sh` wrapper as an installation path or recreate
Alembic baselines for this integration. The installation inputs are the current
schema snapshots:

```sh
bash scripts/export-schema.sh core --check
bash scripts/export-schema.sh response --check
```

These checks compile PostgreSQL DDL offline and compare it with `schema/core.sql`
and `schema/response.sql`; they do not install or alter a database. FlowForm's
bootstrap owns database and role creation, application schemas, search paths,
grants and applying these snapshots to fresh stores. Deferred foreign keys
follow table creation. Permission seeding is a separate explicit command:

```sh
bash scripts/seed-permissions.sh
```

Supply the intended bootstrap/seed credentials separately from application
credentials. Installation is not a container startup hook. This plan does not
reset existing databases, convert legacy records or preserve old credentials.
Cross-database deployment is not one atomic transaction.

Before an AWS deployment, resolve FlowForm's existing IAM database-authentication
requirement against this API's current password-based connection implementation.
Environment-name translation alone does not provide IAM authentication.

## Configuration and signing material

Translate an existing backend environment file into a separate private file:

```sh
uv run python -m scripts.runtime_config --input old-backend.env --output new-backend.env
uv run python -m scripts.generate_signing_keys --directory new-signing-material --key-id initial
uv run python -m scripts.validate_config api --env-file new-backend.env --secrets-dir /run/secrets
uv run python -m scripts.validate_config database --env-file bootstrap.env
uv run python -m scripts.validate_config cleanup --env-file cleanup-worker.env
```

Validation opens no databases or external clients. It checks model constraints,
configured CA readability and submission-key parsing. Add `--require-submissions`
to API validation to require signing and paired KMS keys and a non-development
submission environment on deployed databases. It does not prove AWS permissions,
network reachability, KMS permissions, SES configuration, or Auth0 tenant setup.
Validation errors omit input values and secret material.

Translation maps legacy tracing endpoint/service/sampling names to `OTEL_*`;
explicit standard variables win. Docker/host launchers must pass those variables
to the process, or local commands must use `uv run --env-file new-backend.env`.
Loading `.env` into Pydantic alone does not configure the telemetry SDK's process
environment. The old linkage Secrets Manager ARN cannot be translated into a
KMS ARN: supply `FLOWFORM_ENCRYPTION_LINKAGE_KMS_KEY_ARN` explicitly. Unknown
values are preserved for operator review. Legacy Flask secrets and obsolete
settings are dropped; no signing secret is inferred from the old app secret.

The signing tool creates a new 0700 directory and canonical 0600 secret files,
and refuses to overwrite it. Transfer those files through FlowForm's secret
management; the tool does not publish them. Preserve existing secrets rather
than rerunning it on an established deployment. Permission-secret changes
invalidate grants and other credentials signed with that secret. For submission
key rotation, use a new key ID and retain prior public verification keys until
all old credentials plus clock skew expire. Do not change the stored submission
environment or store namespace during a rename: recovery depends on them.

## Logs and observability

Structured stderr JSON is enabled by default, or selected explicitly with
`FLOWFORM_LOGGING_LOG_JSON=true`. Setting it false selects plain text. JSON
includes timestamp, lowercase level, logger, message, and available request/trace
context. Access events include status and duration. Requests adopt a valid UUID
`X-Request-ID` or generate one; responses expose it through CORS. Queue filters
capture context before handing records to the logging thread. Logged route
paths are templates, excluding invitation tokens and query strings.

OTLP uses standard `OTEL_*` configuration. FlowForm's Alloy receiver/exporters
must support the signals being exported: traces, logs and metrics. Choose OTLP
logs or collected Docker logs as the production ingestion path to avoid double
ingestion. The existing Alloy field extraction should use the JSON fields above.
Add worker/systemd failures to host monitoring. Provider messages and exception
traces still require the destination's normal log retention/access policy.

## Auth0, cleanup and frontend integration

The Auth0 source, secret inventory, activation sequence, environment precautions,
and verification procedure live in `infra/auth0/`. Deploy only after importing
the intended target user identities and making provisioning reachable. A valid cached
UUID from another database cannot be detected locally; use the documented
metadata-key/reset strategy. Claim and provisioning-client settings must agree
between the Action and API. Tenant activation remains an explicit deployment.

`infra/systemd/` contains a cleanup service/timer example and its environment
contract. `scripts/cleanup.sh --retention-days N --batch-size N` is the stable
entry point. Choose retention, image digest, networking, credentials and KMS
access before installing/enabling a schedule. Nonzero exit means failure;
successful cleanup can report zero deletions. This repository does not enable
the timer or start a worker automatically.

`examples/frontend-contracts.json` and its companion README cover document
saves, snapshots, profile IDs and Problem Details. Python tests validate the
fixtures against current contracts; Node's built-in test runner exercises the
Auth0 Action with mocked APIs. `scripts/run-checks.sh` includes the Auth0 gate
and needs Node in addition to the Python toolchain. No npm dependencies are
needed for these tests.

The remaining FlowForm work is to connect these inputs to its image publisher,
Compose/host configuration, SSM/secrets/CDK definitions, Caddy health paths and
redaction rules, Alloy signals, frontend hooks and routes, and CI/MCP tooling.
Then rehearse fresh PostgreSQL installation and KMS/Auth0 behaviour in the
destination environment. Offline SQL generation and mocked tests are not live
database or cloud verification.
