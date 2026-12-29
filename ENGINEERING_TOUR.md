# FlowForm engineering tour

[Start with the project README](README.md) for the product introduction and demo. This tour follows the engineering decisions behind that experience, then identifies the places still being developed.

## Authoring and publishing

The public site has a browser-local demo. Studio runs the Test-suite builder
and form filler. Its [document adapter](frontend/apps/studio-app/src/survey/document.ts)
converts editor field and option identifiers into stable integer keys. Conditions
and answers use those keys even when the author changes the order of questions.

The [Builder tab](frontend/apps/studio-app/src/pages/SurveyWorkspaceTabPages/SurveyBuilderTab.tsx)
loads a draft or creates one from the last published version. Saving includes
the expected revision, so an outdated tab cannot silently overwrite a newer
draft. Publishing creates the definition respondents use. Review the
[version service](backend/app/features/surveys/services/versions.py) for the
server checks and publishing transaction.

## Responding and reviewing answers

A public slug or invitation opens Studio's [respondent page](frontend/apps/studio-app/src/pages/RespondPage.tsx).
The [resolution service](backend/app/features/respondent/services/resolution.py)
evaluates the access policy and returns the published version. A session starts
when the respondent chooses to begin. Studio serializes snapshot requests and
completes the session using the revision acknowledged by the API.

The [snapshot service](backend/app/features/respondent/services/snapshots.py)
checks answers against the published field definitions. Core PostgreSQL holds
the session metadata. Response PostgreSQL stores encrypted answer data. The
[results service](backend/app/features/submissions/service.py) serves authorised
review and exports. The two databases use separate transactions.

## Contracts and local testing

The [OpenAPI exporter](backend/scripts/export_openapi.py) constructs a schema
from the Litestar routes. Run `bash scripts/ci/sync-openapi.sh --check` to
compare the resulting schema and TypeScript client against the checked-in
artifacts. The [Hybrid Local runbook](README.md#hybrid-local) covers fresh
databases, development credentials, Compose startup, browser checks and
disposable PostgreSQL tests.

## Current boundaries

The editor supports the question formats exposed in its add menu and simple
visibility conditions. Compound conditions, matching answers and image blocks
need additional editor and filler support. The public site still uses its
standalone demo. Hybrid Local validation covers the development Compose project.
Deployment infrastructure needs its own review before use.

## Visual evidence

The README's [homepage screenshot](docs/assets/readme/homepage.png) was captured on 27 October 2026 from a local production build at that commit, using a clean browser, light theme, and a 1440-pixel viewport. Its example contains synthetic data. The rules and matching recordings are the existing application assets in `frontend/apps/public-site/public/screenshots/`, reused without modification. These visuals demonstrate the interface, not backend or deployment verification.
