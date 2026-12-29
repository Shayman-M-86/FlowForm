---
title: Survey document reconciliation plan
aliases: ["Survey document reconciliation plan"]
document_type: planning
status: draft
authority: working
verified_evidence_digest: null
last_edited: 2026-12-29
tags: [backend, frontend, infrastructure]
related_code:
  - "../../../backend/app/features/surveys/services/surveys.py"
  - "../../../backend/app/features/respondent/services/sessions.py"
  - "../../../frontend/scripts/generate-types.mjs"
  - "../../../frontend/apps/studio-app/src/pages/SurveyWorkspaceTabPages/SurveyBuilderTab.tsx"
  - "../../../frontend/apps/studio-app/src/pages/RespondPage.tsx"
related_docs: ["FlowForm V2 survey document definition", "FlowForm V2 answer data definition", "Survey document model reference", "Survey document visual guide", "Survey document data structure comparison"]
---

# Survey document reconciliation plan

## Hybrid Local implementation

The reconciliation branch replaces the Flask tree with the tracked API at
`690b19580ea6f59c573f41dfc2593fe94e015d7f` as a merge parent. The development
Compose file builds from `backend/` and initialises fresh core and response
databases using the API's schema snapshots and permission seed. Runtime scripts,
FlowCheck, and the prebuilt native cache wheel stay in the backend workspace.

Studio uses the generated API client for account, project, survey and permission
operations. The portable editor and filler from Test-suite are hosted in
`frontend/apps/studio-app/src/survey/`. Whole documents use optimistic draft
revisions. Publishing creates a version for the respondent routes. Each
submission sends increasing snapshot revisions and completes the acknowledged
revision. The session list and response detail replace the old subject tree.

## Verification and boundaries

The local startup and verification commands are in the repository README.
Run the container, schema, authoring, submission and result checks on a fresh
database. A development AWS login and Auth0 tenant configuration are required
to verify real external connections. Isolated test credentials can exercise
the application independently of tenant configuration.

Deferred work includes tooling relocation, repository reorganisation,
infrastructure simplification, rehearsal, release automation and deployment.
Production readiness and architectural changes each require separate approval.
No legacy schema, response or link conversion is part of this replacement.
