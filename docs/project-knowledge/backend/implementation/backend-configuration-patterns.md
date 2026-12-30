---
title: Backend configuration patterns
aliases: ["Backend configuration patterns"]
document_type: implementation
status: draft
authority: canonical
verified_evidence_digest: null
last_edited: 2026-12-30
tags: [backend, configuration]
related_code:
  - "../../../../backend/app/core/settings.py"
  - "../../../../backend/app/core/app.py"
  - "../../../../backend/app/features/surveys/services/ai_import.py"
change_triggers:
  - "../../../../infra/env/"
  - "../../../../scripts/secrets/"
related_docs:
  - "Backend implementation documentation"
  - "Configuration and secrets"
---

# Backend configuration patterns

The Litestar factory in `app/core/app.py` builds the API from settings in `app/core/settings.py`. Settings read the process environment, the backend environment file and the files named after settings under `/run/secrets`, in that order. Local development supplies two database connections, signing material, the site origin and CORS origins. Publishing requires independent encryption and linkage KMS keys. Auth0 Management settings must be supplied as a pair. The factory owns service lifetimes, logging and optional OpenTelemetry export. See the local development instructions in the repository README and the backend environment example.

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
permission seeding, and cleanup share the same asyncpg connection settings.
`SSL_MODE=verify-full` verifies certificates and hostnames using system trust
or the explicitly configured CA file. `SSL_MODE=disable` is available for
local PostgreSQL. No database-specific cloud client or certificate is needed.
AWS roles and the SDK credential chain remain available to KMS, email and
other AWS actions independently of database authentication.

## Configuration and signing material

Configure the Hybrid Proxmox runtime directly using the current backend settings.
Pass standard `OTEL_*` variables to the process so the telemetry SDK can read them.
Supply a distinct linkage KMS key ARN in `FLOWFORM_ENCRYPTION_LINKAGE_KMS_KEY_ARN`.
A legacy Secrets Manager ARN cannot serve as a KMS key.

For a fresh installation, generate signing material from `backend/`.

```sh
uv run python -m scripts.generate_signing_keys --directory new-signing-material --key-id initial
```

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

## Deployment checks

Use [database initialization](../../data/database-migrations.md) for fresh Proxmox
databases and [authentication](authentication.md) for the Auth0 Action.
Probe `/api/v1/health/live` for process health and `/api/v1/health/ready` for
database availability. A worker shares readiness results for five seconds.
Verify deployed secrets, proxy redaction and Alloy ingestion in Hybrid separately.

## Related documents

- [[implementation-index|Backend implementation documentation]]
- [[configuration|Configuration and secrets]]
