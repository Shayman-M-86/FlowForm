---
title: Submissions
aliases: ["Submissions"]
document_type: domain
status: draft
authority: canonical
verified_evidence_digest: null
last_edited: 2026-12-30
tags: [backend]
related_code:
  - "../../../backend/app/models/orm/submission_session.py"
  - "../../../backend/app/models/orm/encrypted_response.py"
  - "../../../backend/app/features/respondent/routes.py"
  - "../../../backend/tests/test_submission_sessions.py"
  - "../../../frontend/apps/studio-app/src/pages/RespondPage.tsx"
change_triggers:
  - "../../../backend/app/features/respondent/"
related_docs:
  - "Backend knowledge"
  - "Respondent access and continuity"
  - "Links and subjects"
  - "Surveys and versioning"
  - "Responses and encryption"
  - "Data flows"
---

# Submissions

Resolution returns the published document and a short-lived access token. Starting a submission binds a new session to that version. The respondent holds separate snapshot and completion credentials in memory.

Each save replaces the full snapshot at a monotonically increasing decimal string revision. An omitted answer is unanswered, a cleared answer is explicit. The editor's numeric field keys and option keys address answers. Completion uses the last acknowledged revision and the completion token. The response database holds encrypted snapshots, while the core database holds session status and completion metadata. The results API lists sessions and returns the authorised decrypted snapshot on request.

## Related documents

- [Implementation details](../backend/implementation/submission-endpoints.md)

- [[backend-index|Backend knowledge]]
- [[data-flows|Data flows]]
- [[respondent-access-and-continuity|Respondent access and continuity]]
- [[links-and-subjects|Links and subjects]]
- [[surveys-and-versioning|Surveys and versioning]]
