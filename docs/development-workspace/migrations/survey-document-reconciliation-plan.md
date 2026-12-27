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

Replace the contents of `backend/` directly with the new API, then relocate
tooling and helper scripts. Establish the backend and local environment first;
move documentation, update CI and complete local test validation before
adapting the frontend. Redesign infrastructure after the frontend works with
the replacement backend. Do not introduce `backend-next/` or retain a second
Flask implementation as part of this plan.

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

When the frontend phase begins, start with `Test-suite/FLOWFORM-MIGRATION.md`
and its file manifest. Check current API contracts in `FlowForm-New-API/openapi.yaml`,
`examples/frontend-contracts.json`, and
`docs/architecture/survey-access-and-identity.md`. These are sibling repository
paths, not files already imported into FlowForm.

The older V2 definitions and visual guides in this directory describe the
Flask redesign. They remain historical context and descriptions of that
checkout, not the replacement API's wire contract.

## Proposed repository placement

This is the target layout after replacement and relocation, not a description
of files already moved:

| Area | Target owner and location |
| --- | --- |
| API implementation, application tests, Python configuration and lockfile | `backend/app/`, `backend/tests/`, `backend/pyproject.toml`, `backend/uv.lock` |
| Current OpenAPI and fresh database schema snapshots | `backend/openapi.yaml`, `backend/schema/` |
| FlowCheck implementation, its rules and own tests | `tools/flowcheck/` |
| FlowCheck VS Code extension | `tools/flowcheck-vscode/` |
| Development/check/export/configuration/profiling launchers and support code | `scripts/backend/`, with repository-wide orchestration in `scripts/dev/`, `scripts/ci/` and existing tool launchers in `tools/` |
| Runtime startup, health, permission-seeding and cleanup entry points | Small runtime-only scripts in `backend/scripts/`; container-owned paths remain stable |
| FlowForm Cache source, Python wrapper, native tests and prebuilt wheels | `backend/packages/flowform-cache/`; this is a runtime package, not a developer tool |
| Explicit native-wheel rebuild orchestration | `scripts/backend/`, targeting the cache package and refreshing the backend dependency lock |
| Application image recipes and local Compose definitions | Existing owners under `infra/containers/`, updated for the new backend |
| Auth0 action, cleanup-service examples and deployment assets | Appropriate existing `infra/` areas; imported API deployment assets are reviewed before placement |
| Maintained architecture, testing, operational and integration documentation | Existing FlowForm documentation collections after paths and local commands settle |

FlowCheck runs with the backend's Python environment so its providers can
resolve application dependencies. Relocation must update its launcher,
analysis-root discovery, Git-diff path handling, rules, fixtures, editor
configuration and dependency declarations. Distinguish the monorepo root from
the backend analysis root; moving the directory alone is insufficient.

Keep the backend environment and lockfile authoritative for application
dependencies. Adapt local development references to `tools/flowcheck` and
regenerate locks after relocation. Production dependency installation excludes
FlowCheck and other development groups; image builds must still receive any
local dependency metadata required by the locked resolver.

### Native cache build boundary

Retain the cache as a separately versioned package with its Rust sources,
`Cargo.lock`, Python wrapper, tests and prebuilt wheel. Ordinary dependency
installation and backend image builds install that exact locked wheel without
running Cargo, Maturin or a fallback source build.

The current artifact targets CPython 3.15, Linux x86-64 and
`manylinux_2_28`. Keep that interpreter/platform contract explicit in Docker,
local setup and CI. A missing or incompatible wheel should produce an
actionable error pointing to the separate rebuild command. Rebuild when the
cache implementation, Python wrapper, Python ABI or supported target changes;
publish a new package version/artifact and refresh the backend lock hash
together. Do not silently replace a released wheel under an unchanged version.

The rebuild command explicitly provisions its Rust build tools, builds and
tests the wheel, and refreshes the application's dependency reference. The
normal API runtime image contains neither Rust source/build tools nor
FlowCheck. Its ordinary Python dependencies may have separate build needs;
the no-Rust-build rule applies to the cache.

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

Each phase ends with a reviewable checkpoint. The frontend and deployment may
be temporarily incompatible during backend replacement; do not retain obsolete
contracts or declare the entire application working to conceal that boundary.

### 1. Replace the backend

Begin from a committed working tree and record the source API commit being
imported. Remove the old contents of `backend/` and copy the new API's tracked
application, tests, schemas, packages and supporting files into that directory.
Do not copy `.git`, `.venv`, secrets, `.env`, local databases, build caches or
performance artifacts. Keep the separate source checkout intact.

Do not preserve Flask code, old tests or legacy compatibility wrappers. Remove
obsolete imported Alembic configuration, migration launchers and Docker COPY
instructions whose implementation has already been removed. This is a source
replacement, not an old-database upgrade or deletion of running database volumes.

Checkpoint: the replacement contents and their source revision are accounted
for, the app imports under Python 3.15, and no former Flask application remains.

### 2. Relocate tools and scripts

Apply the placement table above. Move FlowCheck and its editor extension into
`tools/`, move development orchestration and helpers into their appropriate
repository script areas, and keep only runtime entry points beside the API.
Preserve the runtime cache package and its pinned wheel.

Update Python import paths, default output paths, project discovery, lockfiles,
VS Code configuration and path-sensitive tests. Update the backend's agent
guide and commands to match its new implementation. Repair mandatory local
hooks that still invoke removed backend commands; the wider CI revision comes
in phase 5.

Checkpoint: commands work when invoked from the repository root and backend,
FlowCheck analyses the intended backend files, and normal installs use the
prebuilt cache wheel.

### 3. Restore local scripts and Docker

Adapt the existing local start, stop, reset, bootstrap, seed and test entry
points rather than adding a parallel script family. Replace Flask/Gunicorn
startup with the API's ASGI launcher. Align Python, build context, COPY paths,
dependency groups, mounts, environment settings, secret-file handling and
health checks across development, test and runtime images.

Use the new `backend/schema/` snapshots for fresh local core and response
stores. Replace incompatible old mock-data loaders or remove them from default
startup until new fixtures exist. Keep reset operations explicit. Separate
database setup from API process startup and verify both readiness and cleanup
entry points. Make only the container/bootstrap changes needed to run the
backend locally; cloud topology redesign remains phase 8.

Checkpoint: a fresh local setup starts, reports readiness against both stores,
can be stopped and restarted, and builds the normal API image without Rust.

### 4. Move and align documentation

Move imported architecture, operational, test and benchmark material into the
appropriate FlowForm documentation owners now that paths and commands have
settled. Keep package-specific documentation with its owner. Resolve duplicate
guidance and distinguish historical Flask/prototype reports from current
behaviour. Preserve the frontend migration manifest as the visual handoff.

Checkpoint: documented setup, package rebuild and verification commands resolve
to the maintained entry points; source-checkout paths are no longer required.

### 5. Update CI and contract tooling

Make CI invoke the local entry points established above for dependency install,
lint, formatting, typing, architecture checks, tests, schema exports, security
checks and image builds. Include changed-path filters for relocated tools and
native packages, and retain a separate explicit native-wheel rebuild job.

Establish offline backend OpenAPI/DDL export and drift checks here. Update
export paths after moving helper scripts. Reworking frontend type/RBAC/schema
generation and its consumers belongs to phase 7. Backend checks must be
independent of the still-incompatible legacy frontend; report that transition
explicitly and restore full frontend contract gates with its integration.

Checkpoint: CI and local commands share the same backend checks, and image
build inputs include the locked native wheel and required local metadata.

### 6. Complete local backend validation

Run the relocated application and tooling checks, unit/contract tests and
integration tests against disposable local PostgreSQL stores. Verify the
backend lifecycle through real HTTP: provision/load an account, create and
save a survey, publish, resolve, start, save snapshots, complete, inspect
results and export. Exercise assigned and authenticated access separately.

Check the built container's runtime dependencies and native-cache startup.
Performance benchmarking remains an explicit exercise, not a requirement of
every development run. Record unavailable real-provider verification rather
than treating substituted providers as production evidence.

Checkpoint: the backend, local scripts and containers form a reproducible
baseline before frontend adaptation starts.

### 7. Integrate and redesign the frontend

First adapt shared API clients, authentication/profile setup, error handling
and generated contracts to the new backend. Fix schema export/generation paths,
RBAC metadata, validation generation and schema drift checks. Replace reliance
on the old node-builder schema snapshot and regenerate all derived files.

Then connect Studio management, versioned document editing, AI import, results
and links. Import Test-suite's portable editor/filler, compose host-owned
toolbar controls and theme tokens, and implement the identity and snapshot
mapping described above. Keep prototype per-answer revisions distinct from
API snapshot revisions. Do not build a frontend against a second API model.

Checkpoint: the complete author/respondent/results/export journey works from
the browser, both themes and desktop/mobile rendering pass QA, and frontend
builds, tests and generated-contract checks pass. Remove superseded frontend
code after replacement coverage passes.

### 8. Redesign and simplify infrastructure

Review the infrastructure from the needs of the now-working system. Simplify
deployment configuration, topology, bootstrapping, secrets, database access,
observability and release operations as a coherent design rather than
accumulating compatibility patches. Retain the separate core/response stores
and the application's intended security boundaries.

Resolve environment-specific database authentication, Auth0 activation, KMS
and signing material, CORS, proxy routing/readiness, cleanup scheduling,
operational checks and release/rollback ownership. Update deployment CI to
match the redesigned infrastructure and rehearse it before activation.

Checkpoint: a fresh target environment can be provisioned, deployed, observed
and recovered using the maintained process. No deployment is part of writing
this plan.

## Infrastructure boundary

The target API is a fresh-start backend. Legacy database upgrades, old-link
compatibility and restoration of old session-resume behaviour are not part of
this integration. No existing database is reset by this planning update.

Local Docker and bootstrap adaptation happens in phase 3. The complete
infrastructure redesign happens in phase 8, after the frontend works. In that
phase, resolve the existing AWS IAM database authentication requirement against
the new API's current password-based connections before AWS deployment. The
replacement API's readiness route is `/health/ready`.

## Status and verification

The replacement API and frontend prototype are still separate repositories.
Their independent development does not establish integrated readiness. This
documentation update records the selected direction; it does not import code,
activate Auth0, run database installation, deploy infrastructure or change
branches. Preserve implementation verification and visual QA results with
their original dates; rerun the relevant gates when the components are joined.
