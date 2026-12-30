---
title: Backend feature slices
aliases: ["Backend feature slices"]
document_type: implementation
status: draft
authority: canonical
verified_evidence_digest: null
last_edited: 2026-12-30
tags: [backend]
related_code:
  - "../../../../backend/openapi.yaml"
  - "../../../../scripts/ci/sync-openapi.sh"
change_triggers:
  - "../../../../backend/app/api/routers.py"
  - "../../../../backend/app/features/"
  - "../../../../backend/app/models/"
related_docs:
  - "Backend implementation documentation"
  - "Backend code organization"
  - "Testing workflow"
---

# Backend feature slices

Start with the owning module under `backend/app/features/`. Keep its request
and response types beside its routes. Register the router in `app/api/routers.py`
under the shared `/api/v1` prefix. Declare guards and dependencies on the route.

A service coordinates policy and transactions. A simple forwarding method is
valid when it preserves the route-to-service boundary. Inject shared services
through `provide_services` in `app/core/factory_functions.py`. Pass request
connections to methods. Keep SQL in the [repository](repository-statements.md).

Run the affected tests with `just test`. For HTTP changes run `just generate`
and `just contracts`. For ORM metadata changes run `just schema` and
`just schema-check`. Review route and dependency changes with `just flowcheck diff`.

## Related documents

- [[implementation-index|Backend implementation documentation]]
- [[code-organization|Backend code organization]]
- [[backend-index|Backend knowledge]]
