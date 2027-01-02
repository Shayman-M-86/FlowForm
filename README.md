# FlowForm

### Surveys that adapt to the people answering them.

Build a survey, choose what happens after each answer, and guide people through the questions that matter to them. FlowForm brings the builder, publishing, participant access, and response review into one project workspace.

**[Try the builder](https://flow-form.com.au/#builder)** · **[Visit the website](https://flow-form.com.au)** · **[Read the engineering tour](ENGINEERING_TOUR.md)**

[![FlowForm homepage: an answer about someone's role reveals a relevant follow-up question.](docs/assets/readme/homepage.png)](https://flow-form.com.au)

*The public website, captured from this repository. The interactive example shows how an answer can change the next question.*

## Why build FlowForm?

A questionnaire rarely needs to ask everyone exactly the same things. A student and a working professional may need different follow-ups. A research team may need to revise a survey while keeping earlier responses meaningful. Some invitations can be shared openly; others belong to a particular participant.

FlowForm brings these concerns together: a flexible experience for the person answering, and a structured workspace for the person running the survey.

It is an independently developed, full-stack project spanning the interface, survey logic, API, database design, access controls, encryption, and infrastructure tooling.

## Take a quick look

**No account is needed for the [public builder demo](https://flow-form.com.au/#builder).**

1. Open the example survey and inspect its questions and rule.
2. Select **Preview form**, then choose **Working professional**.
3. Select **Continue** to see the experience question. Go back and try another answer to see the path change.
4. Return to the builder to edit the example or add your own questions.

The demo saves its draft in your browser. It does not create a Studio project, publish a survey, or send answers to the backend. Use the website's **Create a free account** or **Sign in to Studio** links to explore the full application.

## From a question to a useful response

| Step | What it means |
| --- | --- |
| **Build** | Combine choices, written answers, numbers, dates, ratings, and matching questions. |
| **Adapt** | Use earlier answers to show a follow-up, make a question required, or skip ahead. Preview the journey as you build. |
| **Publish** | Turn a draft into a fixed version. Keep working on the next draft without rewriting the version people already answered. |
| **Share** | Choose public, link-only, or participant-assigned access to suit the survey. |
| **Review** | Inspect or export responses in Studio, with each attempt tied to the survey version that collected it. |

### See the builder in action

[![Animated recording of FlowForm's rule editor and conditional question configuration.](frontend/apps/public-site/public/screenshots/qt-rules.png)](https://flow-form.com.au/#builder)

*An actual product recording. If your Markdown viewer pauses animated PNGs, open the image or try the live demo.*

<details>
<summary>See matching questions in action</summary>

![Animated recording of matching prompts being placed against their corresponding answers.](frontend/apps/public-site/public/screenshots/qt-matching.png)

Matching questions let people connect related items with drag-and-drop or click-to-place interactions.

</details>

## More than a form editor

**Keep work organised.** Projects group surveys and participants. Team permissions determine who can edit content, publish surveys, manage access, and review results.

**Keep published meaning intact.** A response belongs to an exact published version, so a later draft does not silently change the questions behind an earlier answer.

**Give response data deliberate protection.** Answer values are encrypted before storage and kept in a separate database from account, project, and participant records. The authorised backend connects those records when results are requested.

Authorised users can still read results through the application. Separating and encrypting stored answers does not promise complete anonymity.

## Project status

**Beta · Active development.** The public demo provides a hands-on introduction to the shared builder. The repository also contains Studio, the respondent application, the API, encrypted persistence, automated checks, and deployment tooling.

Work continues on checking every path through a published survey and validating completed responses. Automated reminders and broader workflow automation are future direction. The [engineering tour](ENGINEERING_TOUR.md#current-boundaries) explains what still needs work.

---

## How it fits together

The public website introduces the product and runs a standalone demo. **Studio** uses the Test-suite editor and form filler for authenticated authoring and respondent sessions. The Litestar API checks permissions, publishes versions and persists responses.

```mermaid
flowchart TB
    Visitor["Visitor"] --> Site["Public website · Astro<br/>Browser-local builder demo"]
    Team["Survey creator / team"] --> Studio["Studio · React + TypeScript"]
    Respondent["Survey respondent"] --> Filler["Respondent app · Studio build"]
    Shared["Shared schema, styles and UI packages"] -.-> Site
    Shared -.-> Studio
    Shared -.-> Filler
    Studio --> API["Litestar API<br/>Access, publishing and results"]
    Filler --> API
    API --> Core[("Core PostgreSQL<br/>Projects, versions and session metadata")]
    API --> Responses[("Response PostgreSQL<br/>Encrypted answer payloads")]
    API --> Keys["AWS KMS + Secrets Manager<br/>Survey and linkage keys, dev secrets"]
    classDef interface fill:#eef5ff,stroke:#4b78b5,color:#1e3655
    classDef service fill:#edf9f5,stroke:#408677,color:#183f36
    classDef storage fill:#fff8eb,stroke:#ad8746,color:#513e1e
    class Site,Studio,Filler,Shared interface
    class API,Keys service
    class Core,Responses storage
```

*The public demo runs locally in the browser. Persistent survey operations go through the API. The database boxes represent logical stores, not a claim about separate physical servers.*

## Engineering decisions worth exploring

| Decision | Why it matters |
| --- | --- |
| **Published snapshots** | Preserve the meaning of collected responses while authors continue editing. |
| **Studio builder and filler** | Preview the same survey definition respondents see after publication. |
| **Generated API contracts** | Carry backend schemas into TypeScript types, builder constraints, and runtime validators. |
| **Explicit response protection** | Separate identity-bearing metadata from encrypted answers, with decryption behind authorised results requests. |
| **Server-side access decisions** | Treat login, team permissions, and participant invitations as separate responsibilities. |
| **Tests with real PostgreSQL** | Exercise database constraints and persistence behaviour alongside unit and frontend tests. |

The [engineering tour](ENGINEERING_TOUR.md) traces publication, submission and review through the local implementation.

## Technology at a glance

| Area | Main tools |
| --- | --- |
| Public website | Astro, React islands |
| Studio and respondent UI | React, TypeScript, Vite, TanStack Router and Query |
| Shared interface | Tailwind CSS, workspace UI and design tokens |
| Backend | Python 3.15, Litestar, asyncpg, SQLAlchemy |
| Persistence and identity | PostgreSQL, Auth0 |
| Answer protection | Separate survey and linkage keys managed through AWS KMS |
| Tooling | pnpm workspaces, uv, OpenAPI, pytest, Vitest, GitHub Actions |

## Explore the repository

```text
frontend/
  apps/public-site/     Marketing, documentation and local builder demo
  apps/studio-app/      Management UI and respondent experience
  packages/            Shared builder, schema, UI, styles and site shell
backend/app/           API routes, services, repositories and cryptography
backend/tests/         Unit, integration and end-to-end tests
infra/                 Database schemas, containers and deployment definitions
scripts/               Development, contract and documentation tooling
docs/                  Architecture, domain explanations and workflows
```

## Local development

Run `just test` for the backend suite with a disposable PostgreSQL container. It requires Docker and uv, with no AWS login or development secrets. Use `just check` for backend checks, `just security` for the audit and `just contracts` for frontend contract drift.

Use Docker, uv, pnpm and the dev AWS profile. This stack runs on your machine.
The Proxmox hybrid deployment has separate configuration under `infra/deployment/hybrid/`.

Copy each `.*.env.example` in `infra/env/dev/` beside itself without the `.example` suffix.
Do the same for `infra/containers/runtime/development/compose/.env.example`. Keep existing
local files. The standalone API example in `backend/.env.example` is for running outside Compose.
Set the dev domain, audience and both distinct KMS key ARNs in
`infra/env/dev/.backend.env`. Move `FLOWFORM_ENCRYPTION_LINKAGE_KMS_KEY_ARN`
there if you previously set it in Compose’s `.env` or exported it in your shell.
Copy `frontend/apps/studio-app/.env.example` to `.env.local` in that directory.
Set the SPA client ID, domain and API audience. Use the same domain and
audience as the backend. Existing dev configurations need the new
`FLOWFORM_AUTH0_MGMT_ID` and `FLOWFORM_AUTH0_MGMT_DOMAIN` names. Under WSL,
check that `XDG_RUNTIME_DIR` points to a user-owned tmpfs. If it is unset,
create one private directory on the existing shared-memory filesystem with
`export XDG_RUNTIME_DIR="$(mktemp -d /dev/shm/flowform-runtime.XXXXXX)"`.
Keep that value for the stop and restart commands.

Run `just dev` to sign in to AWS if needed, start the stack with existing data
kept, install frontend dependencies and start Studio. The equivalent steps are:

```sh
export AWS_PROFILE=flowform-dev
aws login --profile flowform-dev
scripts/dev/start-dev-stack.sh --keep-data
curl -fsS http://localhost:5000/api/v1/health/ready
pnpm --dir frontend install --frozen-lockfile
pnpm --dir frontend dev:studio
```

Studio and the respondent pages run at http://localhost:5174. Start the public
site in a separate terminal with `pnpm --dir frontend dev:site`. Stop each
frontend with Ctrl+C and run `just stop` to stop Compose.
The local database volumes have distinct API names. A first run creates new
schemas from `backend/schema/core.sql` and `response.sql`, grants access to the
application roles and seeds the permission catalogue. Use
`scripts/dev/start-dev-stack.sh --yes` **only for an intentional full reset**
of both local API volumes. Use the API fixture commands below to add sample data.

The start script fetches the nonprod Auth0 Management credential and optional
OpenAI key into tmpfs. It generates local PostgreSQL passwords and separate
permission and submission signing material, retained across restarts in the
ignored dev secrets directory. Configure AWS access to both KMS keys. Set
`FLOWFORM_AUTH0_PROVISIONING_CLIENT_ID` for the Auth0 login Action in
`backend/infra/auth0/`. A fresh account needs a provisioned UUID in this
database and the matching claim in its API access token. Each fresh database
needs its own provisioning context. The normal login Action cannot call a
loopback address from Auth0. See the local account bootstrap instructions below.

Create a project and survey, start a draft in Builder, add an input, save and
publish. Under Access, use a public slug or copy a survey link. Open it
in a new browser context, start the survey, enter answers and submit. Verify
the completed session in Responses and open its saved snapshot. API logs
are available through the backend Compose service. Check liveness and readiness
at `/api/v1/health/live` and `/api/v1/health/ready`. Tracing is opt-in through
`FLOWFORM_TRACING_ENABLED` and the existing OTLP exporter settings.

Run `just contracts` to check API and frontend artifacts, `just generate` to regenerate them,
and `just schema-check` to verify database snapshots. Use `bash backend/scripts/run-tests.sh --ai` and
`pnpm --dir frontend/apps/studio-app exec vitest run`. Set
`FLOWFORM_TEST_POSTGRES_URL` only for an isolated disposable test database.
A successful local run provides no deployment approval.

### Local account bootstrap

When the dev identity already has a FlowForm UUID in its Auth0 access token,
populate the empty local database with that exact UUID. Use the subject, email
and UUID for your own dev account. This command runs only against the local core
service and refuses conflicting identities. It assigns no project roles.

```sh
just provision-user 'auth0|your-subject' you@example.org 'your-flowform-uuid'
```

Sign in again, check the profile and create a project. The API requires the
FlowForm UUID claim even on the first profile request. Creating an Auth0
Action or changing a tenant is separate work. For an isolated PostgreSQL
test run, `scripts/dev/test-local-api.sh` starts and removes a throwaway
Postgres 17 container and passes its URL only to pytest.

### Local survey fixtures

With the stack running, set `FLOWFORM_DEV_ACCESS_TOKEN` in the current shell
to an API access token for your development account. Keep the token out of files
and shell history. Run `just sample core` to publish a
sample survey. Pass the printed public slug to
`just sample response sample-…` to submit one answer.
These commands target the loopback API. The response loader uses public access.
`just bootstrap --keep-data` starts Compose,
runs both steps and starts Studio. Use a token whose user already exists in the
local database. A new sample project is created on each run.

## FlowCheck

Install Just with `uv tool install rust-just`. From any checkout directory, run `just flowcheck query locate PermissionGuard` to
find a symbol or `just flowcheck diff` to review backend changes. The first run
uses uv to install the locked backend tool group. `just flowcheck check` reports
all current findings, including existing warnings. `just flowcheck contracts`
checks the reviewed security and error-handling implementations.

In VS Code, use **Tasks: Run Task → FlowCheck: Check Backend** or the
[editor extension](tools/flowcheck-vscode/README.md) for diagnostics
and route hovers. See the [FlowCheck guide](tools/flowcheck/README.md)
for queries, optional PATH setup, staged checks and agent hooks.

## Project checks

The CI workflow defines security scanning, backend lint/type checks and PostgreSQL-backed tests, Studio lint/tests/build, the public-site build, contract drift checks, and infrastructure checks. Some jobs are selected by changed paths. These are declared checks; their presence is not a claim that every current branch or deployment has passed them.

Continue with the **[engineering tour](ENGINEERING_TOUR.md)** for the implementation decisions, publishing and encryption diagrams, source entry points, and current limitations.

Questions about the project? [support@flow-form.com.au](mailto:support@flow-form.com.au)
