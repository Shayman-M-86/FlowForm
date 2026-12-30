---
name: integrity-rules-and-sql-constraints
description: Use when adding, renaming, or reviewing FlowForm SQL constraints and integrity-rule mappings.
user-invocable: false
paths:
  - "backend/app/models/orm/**/*.py"
  - "backend/app/database/integrity.py"
  - "backend/app/features/**/repositories/**/*.py"
  - "backend/app/features/**/repository.py"
  - "backend/schema/*.sql"
---

Define named constraints in the owning core or response ORM metadata.
Run `just schema` and inspect both fresh-install snapshots. Never edit them by hand.
Search for the exact PostgreSQL constraint name before renaming it.
Repositories use `constraint_errors` from `app.database.integrity` to translate
known asyncpg errors. Preserve unknown errors and test the conflicting write
as well as the success path. Run `just schema-check` to verify the snapshots.
