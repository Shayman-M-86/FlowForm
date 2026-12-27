---
title: Survey document reconciliation plan
aliases: ["Survey document reconciliation plan"]
document_type: planning
status: draft
authority: working
verified_evidence_digest: null
last_edited: 2026-12-27
tags: [backend, frontend, infrastructure]
related_code:
  - "../../../backend/app/services/surveys.py"
  - "../../../backend/app/services/public_submissions/api/session_management.py"
  - "../../../frontend/scripts/generate-types.mjs"
  - "../../../frontend/apps/studio-app/src/pages/SurveyWorkspaceTabPages/useSurveyBuilderController.ts"
  - "../../../frontend/apps/studio-app/src/pages/RespondPage.tsx"
related_docs: ["FlowForm V2 survey document definition", "FlowForm V2 answer data definition", "Survey document model reference", "Survey document visual guide", "Survey document data structure comparison"]
---

# Survey document reconciliation plan

## Direction

Continue integration work on `codex/reconcile-branches`. Use the sibling
FlowForm-New-API checkout as the replacement backend and Test-suite as the
intended builder and respondent experience. Completing another Flask rewrite
is no longer the integration goal.

Do not bring over changes from `feature`, including its frontend, infrastructure
or tooling changes. Branch cleanup, archive tags and branch deletion are
deferred. This plan does not authorize merging or publishing changes.

## Ownership and source checkouts

The three checkouts currently live under `/home/shayman86/my-repos/`:

| Checkout | Responsibility |
| --- | --- |
| `FlowForm`, branch `codex/reconcile-branches` | Host application, Studio lifecycle and permissions, shared styling, frontend routes, infrastructure and CI. |
| `FlowForm-New-API` | Target backend implementation, published OpenAPI, document and submission contracts, authentication and access rules, database schemas and operational entry points. |
| `Test-suite` | Intended portable document editor, inspector, filler and responsive interactions. Its demo state and persistence remain prototype-only. |

Start the frontend move with `Test-suite/FLOWFORM-MIGRATION.md` and its file
manifest. Check current API contracts in `FlowForm-New-API/openapi.yaml`,
`examples/frontend-contracts.json`, and
`docs/architecture/survey-access-and-identity.md`. These are sibling repository
paths, not files already imported into FlowForm.

The older V2 definitions and visual guides in this directory describe the
Flask redesign. They remain historical context and descriptions of that
checkout, not the replacement API's wire contract.

## Frontend direction

Author a survey as a document: outline, inline editing canvas and inspector,
with Content, Answer and Behaviour panels. Desktop respondents see a continuous
document; mobile respondents progress section by section through the same
renderer. The optional phone frame belongs only to preview.

Move portable surfaces and scoped styles into `@flowform/builder`. Keep the
host responsible for authentication, permissions, version selection, dirty
state, draft recovery, save/publish/archive, AI import, API errors and routing.
Do not move the prototype demo header, palette, global styles, data inspector,
seed data or local-storage store into production.

## Contract differences to resolve

| Concern | Integration requirement |
| --- | --- |
| Definition editing | Save a complete draft document with `expected_revision`; preserve unsaved edits on a 409 conflict. Individual node CRUD is superseded. |
| Identities | Test-suite currently uses typed ULIDs and readable export keys. The API uses numeric field keys scoped to a version and option/prompt/match keys scoped to a field. Define the mapping once at the adapter boundary; preserve identity on rename and reorder. |
| Answer saving | The prototype edits individual answer records. The API accepts complete replacement snapshots with increasing decimal-string revisions. Assemble the entire intended snapshot; omission means unanswered, not preservation of an earlier value. |
| Completion | Finish only after the final snapshot is acknowledged, using the separate completion credential and acknowledged revision. |
| Access and identity | Use current link/public-survey resolution and explicit account association. The target removes browser recognition, automatic subject merging and session resume. |
| Login and errors | Connect Auth0 provisioning and profile loading; support accounts with no projects. Consume Problem Details instead of old string error codes. |
| Results | Read the new session/snapshot responses and use the pinned version to render field and option wording; adapt export and deletion flows. |

Test-suite retains hidden answers locally and excludes hidden fields from
validation and progress. Specify how those retained answers appear in submitted
snapshots; do not let omission silently decide the policy. Required-answer
checks currently belong to the API's client contract. Visibility execution,
global workflow outcomes and advanced interactions need explicit supported
behaviour before they are exposed as production features.

## Implementation sequence

1. Review the current API contracts and pin the frontend mapping and supported
   behaviours. Keep definition revision, snapshot revision and prototype
   per-answer revision distinct.
2. Agree and carry out a bounded import of the API into FlowForm. The final
   backend location is `backend/`; any temporary side-by-side location is an
   implementation choice, not work already performed.
3. Connect local development, API contract generation and CI. Regenerate
   frontend types and RBAC metadata from the replacement API rather than
   copying generated files from `feature` or the old builder snapshot.
4. Connect authentication, profile, projects, surveys, membership and invitations
   to the replacement API, preserving the host's application responsibilities.
5. Import Test-suite's portable editor and filler under temporary non-colliding
   exports. Adapt Studio and respondent hosts, compose toolbar controls and
   integrate FlowForm theme tokens in both applications.
6. Prove one full journey: create, edit, save, reload, publish, resolve, start,
   save snapshots, complete, inspect results and export. Include assigned and
   authenticated access, save conflicts and desktop/mobile interaction.
7. Connect deployment inputs and rehearse the fresh backend environment before
   switching active traffic. Remove superseded code only after the replacement
   journey and operational checks pass.

## Infrastructure boundary

The target API is a fresh-start backend. Legacy database upgrades, old-link
compatibility and restoration of old session-resume behaviour are not part of
this integration. No existing database is reset by this planning update.

Review Python 3.15 and native-wheel platform support, ASGI startup, image build
contexts, fresh schema/bootstrap ownership, permission seeding, signing and KMS
configuration, Auth0 activation, CORS, cleanup scheduling and observability.
Update Caddy's readiness path to `/health/ready` when switching the runtime.
Resolve the existing AWS IAM database authentication requirement against the
new API's current password-based connections before AWS deployment.

## Status and verification

The replacement API and frontend prototype are still separate repositories.
Their independent development does not establish integrated readiness. This
documentation update records the selected direction; it does not import code,
activate Auth0, run database installation, deploy infrastructure or change
branches. Preserve implementation verification and visual QA results with
their original dates; rerun the relevant gates when the components are joined.
