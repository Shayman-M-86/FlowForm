---
title: Data flows
aliases: ["Data flows"]
document_type: architecture
status: draft
authority: canonical
verified_evidence_digest: null
last_edited: 2026-12-30
tags: [backend, frontend, security]
related_code:
  - "../../../backend/app/features/surveys/services/surveys.py"
  - "../../../backend/app/features/submissions/schemas.py"
change_triggers:
  - "../../../backend/app/features/"
  - "../../../backend/app/features/respondent/"
  - "../../../backend/app/capabilities/encryption/"
related_docs:
  - "Backend knowledge"
  - "Surveys and versioning"
  - "Links and subjects"
  - "Submissions"
  - "Responses and encryption"
---

# Data flows

Studio sends an Auth0 access token to the Litestar API. The profile comes from `GET /api/v1/account/profile`. Permissions guard project and survey operations. A published document supplies respondent access, which starts a submission session. Each decimal revision replaces the encrypted response snapshot. Completion and session metadata belong to core, while the separate response store holds the encrypted answers. Studio lists sessions and reads individual responses subject to the submission permission.

## Related documents

- [[backend-index|Backend knowledge]]
- [[surveys-and-versioning|Surveys and versioning]]
- [[links-and-subjects|Links and subjects]]
- [[submissions|Submissions]]
