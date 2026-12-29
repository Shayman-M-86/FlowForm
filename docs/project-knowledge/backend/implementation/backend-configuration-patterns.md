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

## Related documents

- [[implementation-index|Backend implementation documentation]]
- [[configuration|Configuration and secrets]]
