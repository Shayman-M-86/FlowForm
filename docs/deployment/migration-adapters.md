# Preparing the API for the FlowForm repository

This repository supplies the application and its operational entry points.
FlowForm owns host bootstrap, Compose topology, CDK/SSM resources, proxy routing,
the frontend, and any conversion of existing data. The commands below do not
automatically deploy infrastructure or alter Auth0.

## Runtime and database connections

The production Dockerfile targets Python 3.14 on Linux x86-64, matching the
bundled cache wheel. It serves ASGI on port 5000 with two workers by default.
`HOST`, `PORT`, and `WEB_CONCURRENCY` configure `scripts/start.sh`. Override the
health probe URL when changing the port. The API needs writable `/dev/shm`,
including when the root filesystem is read-only. The cleanup worker does not
open the key cache. Other platforms need a separately built native wheel.

For RDS IAM, configure both databases independently:

```dotenv
DATABASE_CORE_AUTH_MODE=iam
DATABASE_CORE_HOST=your-real-instance.ap-southeast-2.rds.amazonaws.com
DATABASE_CORE_PORT=5432
DATABASE_CORE_NAME=flowform_core
DATABASE_CORE_APP_USER=flowform_core_app
DATABASE_CORE_SSL_CA_FILE=/etc/ssl/certs/aws-rds-ap-southeast-2-bundle.pem
FLOWFORM_AWS_REGION=ap-southeast-2
```

Use equivalent `DATABASE_RESPONSE_*` settings. A passwordless
`postgresql+asyncpg://user@hostname/database` URL is also supported with
`AUTH_MODE=iam`. Static passwords, URL query options, SQLite, and disabled TLS
are refused in IAM mode. The exact URL target is signed. Each physical asyncpg
connection requests a fresh token; the AWS SDK refreshes credentials through
its provider chain. API workers, Alembic, permission seeding, and cleanup share
the same engine configuration and client lifecycle. An IAM client is opened
once per engine lifecycle and closed after engine disposal.

IAM always verifies certificates and hostnames. The image includes the pinned
regional RDS CA bundle above; override the CA file for a different trust chain
or local tooling. `SSL_MODE=verify-full` also enables verified TLS for password
connections, using system trust if no CA file is provided. `SSL_MODE=disable`
is available for local password-authenticated PostgreSQL. AWS roles and database
users still need the destination's `rds-db:connect` grant and `rds_iam` membership.
Hybrid credential-provider files/endpoints and proxy settings remain host setup.

## Database installation and version history

Both PostgreSQL stores have independent frozen Alembic baselines. Run commands
as a migration role able to create objects in the intended application schema:

```sh
bash scripts/migrate.sh core upgrade head
bash scripts/migrate.sh response upgrade head
bash scripts/seed-permissions.sh
```

These commands mutate databases only when explicitly invoked. They are not
container startup hooks. Migrations and seeding load only database/AWS settings;
they do not require Auth0, web origins or signing secrets. A core-only command
can run with only `DATABASE_CORE_*` configuration. The seeder preserves existing
permission rows and uses a transaction. Migration and seed roles may differ
from the application role; supply the appropriate connection configuration.

Review generated SQL without connecting:

```sh
DATABASE_CORE_URL=postgresql+asyncpg://migrator@db.invalid/core \
  bash scripts/migrate.sh core upgrade head --sql
DATABASE_RESPONSE_URL=postgresql+asyncpg://migrator@db.invalid/response \
  bash scripts/migrate.sh response upgrade head --sql
```

Versioned migrations target PostgreSQL. SQLite remains a lightweight test
harness, not a deployment migration target. The initial revisions do not create
database roles, databases, application schemas, or grants. FlowForm's bootstrap
continues to own those, including role search paths for `core_app` and
`response_app`. Deferred foreign keys are applied after tables are created.
Downgrading a baseline drops its owned tables with CASCADE; do not use downgrade
as a data-preserving production rollback.

The generated `schema/core.sql` and `schema/response.sql` are current-schema
snapshots for fresh SQL bootstrap. Choose Alembic installation OR snapshot
installation; do not execute both against the same empty schema. A database
installed from snapshots needs an explicitly reviewed Alembic stamp at the
matching revision before subsequent migrations. Never stamp an old FlowForm
database as current without checking/converting its schema. Initial migrations
are immutable; future ORM changes need new revisions, not regenerated baselines.

The old database contains incompatible user IDs, subject/participant relations,
sessions, key material, and response storage. These baselines do not convert it.
Preserving existing data, distributed links, or active sessions is a separate
cutover task in FlowForm. Cross-database deployment is not one atomic transaction.

## Configuration and signing material

Translate an existing backend environment file into a separate private file:

```sh
uv run python -m scripts.runtime_config --input old-backend.env --output new-backend.env
uv run python -m scripts.generate_signing_keys --directory new-signing-material --key-id initial
uv run python -m scripts.validate_config api --env-file new-backend.env --secrets-dir /run/secrets
uv run python -m scripts.validate_config database --env-file migration.env
uv run python -m scripts.validate_config cleanup --env-file cleanup-worker.env
```

Validation opens no databases or external clients. It checks model constraints,
configured CA readability and submission-key parsing. Add `--require-submissions`
to API validation to require signing and paired KMS keys and a non-development
submission environment on deployed databases. It does not prove IAM grants,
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

The Auth0 source, secret inventory, activation sequence, migration precautions,
and verification procedure live in `infra/auth0/`. Deploy only after importing
the correct user UUID mapping and making provisioning reachable. A valid cached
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
Then rehearse actual PostgreSQL migration and RDS/KMS/Auth0 behaviour in the
destination environment. Offline SQL generation and mocked tests are not live
database or cloud verification.
