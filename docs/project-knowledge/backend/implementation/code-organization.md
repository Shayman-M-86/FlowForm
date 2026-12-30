---
title: Backend code organization
aliases: ["Backend code organization"]
document_type: implementation
status: draft
authority: canonical
verified_evidence_digest: null
last_edited: 2026-12-30
tags: [backend]
related_code:
  - "../../../../backend/app/core/app.py"
change_triggers:
  - "../../../../backend/app/features/"
  - "../../../../backend/app/models/schema/"
  - "../../../../backend/app/repositories/"
  - "../../../../backend/app/database/"
related_docs:
  - "Backend implementation documentation"
  - "Backend knowledge"
---

# Backend code organization

The Litestar factory in `app/core/app.py` composes the application. Routes, request contracts, services and repositories live under `app/features`. Shared guards and middleware live under `app/api`. Survey content, answer specifications and documents live under `app/models/schema/survey_document`. SQLAlchemy metadata defines the two installation snapshots. Runtime repositories use asyncpg. See the [component map](codebase-map.md) for dependency lifetimes and [repository statements](repository-statements.md) for transaction ownership.

## Related documents

- [[implementation-index|Backend implementation documentation]]
- [[feature-slices|Backend feature slices]]
- [[backend-index|Backend knowledge]]
