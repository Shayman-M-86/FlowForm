---
title: Database migrations
aliases: ["Database migrations"]
document_type: workflow
status: draft
authority: canonical
verified_evidence_digest: null
last_edited: 2026-12-30
tags: [backend]
related_code:
  - "../../../backend/scripts/run-tests.sh"
change_triggers:
  - "../../../infra/database/init/"
  - "../../../scripts/dev/sample-data/sample.py"
  - "../../../backend/app/models/orm/"
  - "../../../backend/app/database/integrity.py"
related_docs:
  - "Data knowledge"
  - "Responses and encryption"
  - "Configuration and secrets"
---

# Database migrations

The ORM metadata produces `backend/schema/core.sql` and `response.sql`.
Local and Hybrid PostgreSQL initialization use these fresh-install snapshots.
Hybrid hosts the databases on Proxmox. The old AWS bootstrap awaits retirement.
Incremental migrations are deferred.

## Change boundary

A database change can affect the core schema, response schema, role and grant
templates, SQLAlchemy mappings, API models, domain services, error translation,
and API-generated sample data. The core and response schemas remain separate: response data
should not gain direct core identifiers or database-level foreign keys merely
to simplify an application query. Constraint names are also part of the
application contract where integrity-error handling maps them to domain errors.

## Disposable-database workflow

1. Update the ORM models and run `just schema` to regenerate both snapshots
   under `backend/schema/`. Adjust initialization templates for role or grant changes.
2. Align the service and API contracts. If sample requests change, update
   `scripts/dev/sample-data/sample.py`. Run `just sample both` against the local
   stack with a development access token to publish a survey and submit a response.
3. Add or adjust tests for supported behaviour and important database
   enforcement.
4. Run `just schema-check` and `just test` against disposable PostgreSQL.
   For role and grant changes also exercise [container initialization](../../../infra/database/init/init_readme.md)
   with an empty data directory. Restarting an existing volume does not apply new SQL.

## Related documents

- [[data-index|Data knowledge]]
- [[responses-and-encryption|Responses and encryption]]
- [[configuration|Configuration and secrets]]
