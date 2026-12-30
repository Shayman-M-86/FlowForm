# FlowForm post-migration architecture review

**Five active tasks remain.** Work through #12, #13, #15 and #24, then finish with #27. Rust automation is a required follow-up. Frontend work has its own review.

Hybrid is the deployment target. Proxmox hosts the application runtimes and PostgreSQL databases locally. AWS supplies selected supporting services. Retire AWS-only runtime infrastructure while preserving everything Hybrid consumes.

Task numbers continue the [original cleanup plan](CLEANUP_PLAN.md).

## Finished

- [x] **#12 · Repository changes** — Mounted the API under `/api/v1`, aligned clients, Auth0, proxies and probes, and added [operational contract tests](backend/tests/test_operational_contracts.py). Live verification remains open.
- [x] **#14 · Database runtime** — Consolidated application access, seeding and readiness on asyncpg. Kept SQLAlchemy schema metadata. Liveness skips the database. Each worker shares readiness results for five seconds.
- [x] **#15 · Backend telemetry** — Instrumented asyncpg, suppressed readiness spans and updated benchmark pool monitoring. Alloy delivery remains open.
- [x] **#17 · Commands and contracts** — Unified generation and read-only checks through Just. Removed the pre-commit contract check.
- [x] **#18 · Scripts and schema** — Removed redundant wrappers, manual schema documentation and unused utilities. Retained compact pytest output, security checks, startup, health and signing tools.
- [x] **#19 · CI** — Scoped jobs by ownership and changed paths. Grouped offline tooling tests with their existing environments.
- [x] **#23 · Performance** — Unified endpoint latency, concurrent load and optional profiling under `just profile-api`.
- [x] **#25 · Developer tooling** — Updated FlowCheck, agent guidance and generated API documentation. MCP reads the committed OpenAPI contract offline by default.
- [x] **#26 · Documentation** — Reconciled backend guides and separated historical research and design proposals from current guidance.
- [x] **Other cleanup** — Simplified local startup and secret preparation, removed obsolete CDK lint exceptions and corrected coverage targets. The development stack and CDK coverage were not run for those changes.

## Remaining infrastructure work

### #12 · Verify deployed probes and invitation redaction — Critical

**Partial · Hybrid still runs the previous API.** Direct requests to the app host and requests through Hybrid Caddy returned 404 for both `/api/v1/health/live` and `/api/v1/health/ready`. Both returned 200 for `/api/v1/system/health/ready`, which the deployed proxy still probes. Changing the proxy alone would mark the running backend unhealthy.

- [x] Separate liveness and readiness in [rehearsal verification](infra/deployment/proxmox/scripts/lib/cmd_verify.sh). Host bootstrap and Caddy continue to require readiness.
- [x] Compare [image defaults](infra/containers/images/caddy/Caddyfile), [Hybrid](infra/containers/runtime/proxmox/hybrid/services/caddy/Caddyfile) and [rehearsal](infra/containers/runtime/proxmox/rehearsal/services/caddy/Caddyfile.proxy). A [shared test](backend/tests/test_operational_contracts.py) checks the invitation URI and Referer filters in all three independently mounted files.
- [x] Send a synthetic marker through Hybrid Caddy. The invitation request returned 404. Caddy logged one redacted entry and no raw marker. A malformed bearer token on `GET /api/v1/account/profile` returned 401. This checks rejection only.
- [ ] Roll out the migrated API and matching proxy configuration together after validating #13. Repeat both health checks from the app host and through Caddy. Expect 200 for each on a healthy deployment.
- [ ] Verify `GET /api/v1/account/profile` with a valid user token. Rehearsal uses a fake JWT and expects 401.
- [ ] Repeat the synthetic invitation check on the migrated route and confirm the forwarded Loki record is also redacted. Local Caddy output alone cannot establish delivery.

### #13 · Validate Hybrid provisioning — Critical

Follow the configuration from [Proxmox provisioning](infra/deployment/proxmox/) through [Hybrid runtime files](infra/containers/runtime/proxmox/hybrid/) to [backend settings](backend/app/core/settings.py). Missing values in AWS Compose do not establish a gap in Hybrid.

- [ ] Verify permission signing, submission signing and verification keys, the submission environment, distinct survey and linkage KMS keys, Auth0 settings and database credentials in the rendered Proxmox configuration.
- [ ] Trace which values come from AWS services and which come from local provisioning. Update [runtime parameters](infra/contracts/runtime-parameters.json) only where Hybrid consumes them.
- [ ] Verify the rendered Hybrid configuration against the backend settings during provisioning.
- [ ] Confirm the survey and linkage KMS identifiers resolve to distinct keys. Resolve the discrepancy between local startup and backend validation so a reused key is rejected consistently.
- [ ] Verify core and response credentials, TLS settings and access under the actual application roles. Keep PostgreSQL password authentication. AWS-only RDS IAM support is outside scope.

### #15 · Verify observability end to end — High

The backend supports OTLP traces, metrics and logs. The reviewed app receiver forwarded traces, while Docker sent container logs separately to Loki. Confirm the deployed paths before enabling additional exporters.

- [ ] Compare [backend telemetry](backend/app/integrations/observability.py) and rendered OTEL settings with [app Alloy](infra/containers/images/alloy/config/app.alloy) and [proxy Alloy](infra/containers/images/alloy/config/proxy.alloy). Remove legacy variable names still in use.
- [ ] Choose one ingestion path for application logs. Forward intended signals and disable unused exporters.
- [ ] Follow one request through proxy, application and database spans. Verify correlated logs arrive once, expected metrics arrive, and readiness probes stay out of database traces.

### #24 · Retire AWS-only runtime and database provisioning — High

Establish what Hybrid still uses before deleting definitions. Repository cleanup and decommissioning live resources are separate decisions.

- [ ] Identify AWS-only runtime definitions in [AWS Compose](infra/containers/runtime/aws/), [CDK](infra/deployment/aws/cdk/) and [deployment scripts](infra/deployment/aws/scripts/). Remove those definitions and their dedicated CI jobs, tests and publishing steps once shared consumers have been identified.
- [ ] Trace the AWS-supplied VM image through [machine image tooling](infra/machine-images/) to the Proxmox VM build. The image is a likely removal candidate. Confirm whether Proxmox still derives its base image or host assets from it before retiring the image and its build pipeline.
- [ ] Preserve AWS resources and permissions consumed by Hybrid. Check shared bootstrap scripts, container images and rehearsal tooling individually before removing them.
- [ ] Resolve bootstrap duplication here. Preserve required role, grant and initialization steps in [local and Hybrid initialization](infra/database/init/). Verify fresh installs from [both snapshots](backend/schema/) before removing the old database bootstrap.

### #27 · Simplify retained infrastructure scripts — IMPORTANT · DO LAST

Start after #12, #13, #15 and #24. Reassess surviving scripts against their actual callers. File length alone is insufficient reason to rewrite them.

- [ ] Identify repeated environment rendering, secret preparation, database authentication and image-manifest handling.
- [ ] Consolidate shared Caddy and readiness behaviour still duplicated across Hybrid and rehearsal. Preserve environment-specific responsibilities.
- [ ] Keep straightforward command coordination in shell. Extract complex transformations only where that removes duplication or makes failure cases easier to test.

The original review identified these files. Skip anything retired under #24.

| File | Approximate lines |
|---|---:|
| [bootstrap-app.sh](infra/machine-images/definitions/app/host-assets/bin/bootstrap-app.sh) | 544 |
| [publish-staging-images.sh](infra/deployment/aws/scripts/publish-staging-images.sh) | 477 |
| [proxmox-source.sh](infra/machine-images/tooling/lib/actions/proxmox-source.sh) | 454 |
| [rehearsal-secrets.sh](infra/deployment/proxmox/scripts/lib/rehearsal-secrets.sh) | 450 |
| [bootstrap-database.sh](infra/deployment/aws/scripts/bootstrap-database.sh) | 432 |
| [build_edge_routing.py](infra/deployment/grafana/build_edge_routing.py) | 408 |
| [bootstrap-common.sh](infra/machine-images/shared/host-assets/bin/bootstrap-common.sh) | 404 |

## Deferred work

### #19a · Rust automation — HIGH PRIORITY · MUST ADDRESS LATER

> A change to the Rust source can pass CI while deployment installs an older wheel. The release process needs a reliable link between the source, the tested wheel and the installed artifact.

The [manual build script](backend/packages/flowform-cache/build-wheel.sh) uses Cargo, Maturin and Zig to build a CPython 3.15 Linux x86-64 wheel and refresh the backend lockfile. [Backend dependencies](backend/pyproject.toml) point to that wheel in Git. The [backend Dockerfile](infra/containers/images/backend/Dockerfile) copies and installs it. No separate package publication or Rust build step was found in the deployment workflows.

[CI](.github/workflows/ci.yml) runs Python tests against the installed package on relevant changes. The [distribution test](backend/packages/flowform-cache/tests/test_distribution.py) checks the wheel filename, version and lockfile digest. Neither check ties the wheel to the current Rust source. CI does not run Cargo tests.

- [ ] Decide whether to build during image creation or build once in CI and reuse a verified artifact. A separate package registry is optional.
- [ ] Automate locked Rust tests and wheel builds when source, dependencies, toolchain or target inputs change. Test the resulting wheel through Python.
- [ ] Ensure the backend image consumes the verified artifact for those inputs. Fail the release if it is stale, missing or incompatible.

### #20–22 · Separate frontend review

These decisions do not block infrastructure cleanup.

- [ ] **#20 · Survey contracts.** Compare the [editor model](frontend/apps/studio-app/src/survey/model/survey.ts), [document adapter](frontend/apps/studio-app/src/survey/document.ts) and [API contract](backend/app/models/schema/survey_document/). Identify one owner for persisted survey content. Keep transient editing state local. Retain [legacy builder schemas](frontend/packages/schema/legacy-builder-schemas.yaml) until [type generation](frontend/scripts/generate-types.mjs) and the [builder prompt test](frontend/apps/studio-app/tests/builder/surveyNodePrompt.test.ts) both use the replacement.
- [ ] **#21 · Respondent behaviour.** Identify decisions that depend on English error text and define stable problem identifiers for them. Review save retries, acknowledgement ordering and completion against the last accepted revision. Preserve the difference between a failed save and a lost acknowledgement.
- [ ] **#22 · UI and client ownership.** Separate survey access responsibilities where they change independently. Compare the [Studio](frontend/apps/studio-app/src/api/client.ts) and [respondent](frontend/apps/studio-app/src/api/respondentClient.ts) clients for shared transport logic while preserving authentication differences.
- [ ] **#22 · Demonstration pages.** Check production inclusion and developer use of [UI test](frontend/apps/studio-app/src/routes/_studio/ui-test/index.tsx) and [UI test 2](frontend/apps/studio-app/src/routes/_studio/ui-test-2/index.tsx). Delete unused pages with their routes. Move useful demos to development-only tooling.

### #16 · Backend concerns — Reopen only on demand

No standalone refactor is planned. These are the conditions for reconsidering each concern.

| Item | Why leave it alone | When to revisit |
|---|---|---|
| 16a · Service registration (§2.3) | Replacing introspection would change shared dependency wiring. | Registration fails, becomes difficult to diagnose or blocks a new dependency. |
| 16b · Email worker scaffold (§2.4) | The small adapter has no active worker runtime. | Decide its fate when implementing or explicitly abandoning background email delivery. |
| 16c · Service forwarding (§2.6) | Thin methods preserve the route-to-service boundary enforced by FlowCheck. | A specific feature duplicates policy or the service boundary changes. |
| 16d · Cleanup worker location (§2.7) | Separating initialization from batch processing is useful. Moving the entry point affects scheduled execution. | Another worker needs shared startup logic or the scheduling contract changes. |

### Other decisions on hold

| Concern | Current decision | When to revisit |
|---|---|---|
| Incremental schema migrations | Use fresh-install SQL snapshots. Restarting an existing volume does not upgrade it. | Before changing a database whose data must survive. |
| Development startup | Keep the [startup](scripts/dev/start-dev-stack.sh) and [secret preparation](scripts/secrets/fetch-dev-secrets.sh) boundaries, reset confirmation, credential preservation, tmpfs safeguards and readiness checks. | Recurring setup failures or maintenance costs justify a larger change. |
| FlowCheck in CI | Keep the staged hook and local architecture command. | Missed regressions justify a hosted gate and its runtime. |
| Tooling tests in CI | Keep FlowCheck’s own suite and VS Code extension tests local. | Repeated tooling regressions warrant a scoped job. Rust automation remains separately required under #19a. |
