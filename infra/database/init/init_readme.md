# PostgreSQL initialization

Run `just schema` from the checkout to regenerate [the two backend snapshots](../../../backend/schema/).
The core snapshot includes the initial permission catalogue. CI checks both snapshots for drift.
Use these files only for fresh databases. Existing volumes and databases require a separate upgrade.

## Local and Proxmox containers

Mount this directory at `/docker-entrypoint-initdb.d` and the generated SQL directory at
`/schema`, both read-only. PostgreSQL runs `00-render-and-run.sh` on first initialization.
Set `POSTGRES_USER` and `POSTGRES_DB` for the initialization connection.

- `DATABASE_INIT_TARGET=core` or `response` initializes one existing database per container.
- `DATABASE_INIT_TARGET=all` creates both databases in one cluster using the shared templates.

For each selected database supply `DATABASE_CORE_NAME`, `DATABASE_CORE_APP_USER` and
`DATABASE_CORE_APP_PASSWORD_FILE`, or the corresponding `DATABASE_RESPONSE_*` variables.
The templates assign objects to `flowform_owner` and grant the runtime roles access.

## Legacy AWS bootstrap

Retained for retirement. Hybrid runs PostgreSQL on Proxmox.

The [CDK bootstrap stack](../../deployment/aws/cdk/flowform_infra/stacks/database_bootstrap_stack.py)
packages the same snapshots alongside the RDS role, grant and verification scripts in `aws/`.
When changing a released bootstrap input, increment `BOOTSTRAP_VERSION` and update its stack test.
The reconciler rejects a different checksum for a recorded version and refuses an unexpected table set.
