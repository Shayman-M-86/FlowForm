# FlowForm post-migration cleanup

Work through one section at a time. Check off an item when the change and its relevant verification are complete. Paths describe the starting inventory. Confirm remaining consumers before removing files.

## 1. Backend documentation

Merge by subject into existing Docsys pages. Keep current behaviour in `docs/project-knowledge/` and proposals, experiments and historical records in `docs/development-workspace/`. Start with `docs/docs-index.md`. The paths below are relative to `backend/docs/` unless stated otherwise.

- [x] Move all 33 files from `backend/docs/` and the complexity baseline into Docsys. Link the draft pages from their subject indexes and retain the SQL as historical reference. The remaining editorial checks below are separate from the move.
- [ ] Reconcile `architecture/codebase-map.md` and `architecture/repository-statements.md` with the existing backend implementation pages, including `code-organization.md` and `feature-slices.md`.
- [ ] Merge `architecture/authentication.md` and `architecture/survey-access-and-identity.md` into the relevant authentication and respondent access pages.
- [ ] Reconcile `architecture/submission-endpoints.md` and `architecture/submission-profile-v1.md` with current submission contracts. Review `architecture/submission-session-schema.sql` for archival or deletion.
- [ ] Review `architecture/encryption-architecture-idea/` (README, design decisions and chapters 01–13). Separate implemented behaviour from proposals.
- [ ] Review `deployment/migration-adapters.md` for remaining operational guidance and retire obsolete transition notes.
- [ ] Merge `AI code quality tooling/{context,Semantic-analysis,Violation-examples}.md` into FlowCheck documentation.
- [ ] Capture repeatable testing guidance from `testing/api-benchmarks.md` and `testing/api-performance.md`.
- [ ] Classify research and measurements in `testing/{api-latency,postgres-driver-pooling-research,snapshot-speedup-experiments,snapshot-sql-template-benchmark,submission-timing-analysis}.md` and `backend/COMPLEXITY_BASELINE.md`.
- [ ] Review overlap in `backend/README.md`, `backend/CLAUDE.md`, `backend/AGENTS.md`, root `ENGINEERING_TOUR.md` and `infra/database/init/init_readme.md`. Keep useful local entry points.
- [x] Update links, related code references and generated indexes. Verify Docsys coverage before retiring superseded copies under `backend/docs/`.

## 2. Shared commands and FlowCheck

- [x] Introduce a root `justfile`. Verify `just flowcheck` from the root and nested directories, including path arguments and extra flags.
- [x] Move `backend/packages/flowcheck/` and `backend/packages/flowcheck-vscode/` under `tools/` with their tests. Keep the architecture and system models with FlowCheck and hotspot overrides in the backend project.
- [x] Reconcile `backend/pyproject.toml`, `backend/uv.lock` and `backend/Dockerfile` with the new tooling paths. Preserve analysis against the backend interpreter and keep `.flowcheck/` local.
- [x] Update `.githooks/pre-commit`, editor tasks, agent hooks, guides and `backend/scripts/run-checks.sh`. Verify staged checks, analyser tests and extension tests.
- [x] Retire duplicate launchers `flowcheck` and `backend/packages/flowcheck/bin/flowcheck` once their callers have moved.

## 3. Editor and agent configuration

- [x] Merge `backend/.vscode/{settings.json,tasks.json,extensions.json,flowform.code-workspace}` into the root equivalents.
- [x] Consolidate `backend/.claude/settings.json` and `backend/.claude/hooks/{flowcheck_suggest.py,test_flowcheck_suggest.py}` with root `.claude/`. Check `.codex/hooks.json` too.
- [x] Remove the root Pyright configuration and its pre-commit reference. Use Pyrefly for the backend and retain the CDK Pyright configuration.
- [x] Refresh `.claude/repomap-config.json`, `.claude/rules/repomap/backend-*.md` and `.claude/rules/backend-{layers,tests}.md` for the new API structure.

## 4. Container builds and startup

- [x] Consolidate `backend/Dockerfile` and `infra/containers/images/backend/Dockerfile` under one image owner. Reconcile root and backend `.dockerignore` files and build contexts.
- [x] Align `infra/containers/runtime/development/compose/compose.yml` and `infra/containers/runtime/aws/common/compose/app.yml` with Litestar/Uvicorn. Remove the old Gunicorn and WSGI command.
- [x] Update `infra/contracts/image-sources.json`, `infra/containers/runtime/proxmox/rehearsal/services/registry/build-and-push-backend.sh` and `infra/tests/containers/test-container-invariants.sh`.
- [x] Settle ownership of `backend/scripts/start.sh` and `healthcheck.py`. The image owns startup and readiness.
- [x] Build and smoke-test the image with Docker, including the readiness probe.

## 5. Database schema, migrations and initialization

- [x] Keep generated `backend/schema/{core,response}.sql` as the shared fresh-install inputs. Preserve generation and drift checks in `backend/scripts/export_schema.py`, `run-checks.sh` and `backend/tests/test_migration_adapters.py`.
- [x] Remove the unusable Alembic configuration and launcher. No revision history exists. Seed fresh core databases from the generated catalogue and keep `seed-permissions.sh` for adding missing permissions.
- [x] Review `infra/database/init/00-render-and-run.sh`, `templates/{core,response,shared}/` and `aws/` for role creation, schema loading, grants and verification.
- [x] Align `infra/deployment/bootstrap/bootstrap-db.sh` and `infra/deployment/aws/scripts/bootstrap-database.sh` with the same inputs.
- [x] Switch `infra/containers/runtime/proxmox/{hybrid,rehearsal}/compose/db.yml` from v4 SQL to the snapshots already used by local development.
- [x] Update AWS CDK under `infra/deployment/aws/cdk/flowform_infra/`, including `database_bootstrap/bootstrap/{Dockerfile,models.py}` and `stacks/database_bootstrap_stack.py`. Update CDK `tests/test_database_bootstrap{,_stack}.py`.
- [x] Verify both databases, grants and permission seeds across bootstrap paths. Retire `infra/database/init/schema/flowform_{core,response}_db_schema_v4.sql` after remaining consumers are gone.

## 6. Tests and CI

- [x] Run Python 3.15 and the locked backend environment in CI. Remove the dedicated test Dockerfile and test Compose overlays.
- [x] Use `scripts/dev/test-local-api.sh` locally and in CI with disposable PostgreSQL and retain XML coverage reporting.
- [x] Expose `just test`, `just check`, `just security` and `just contracts`. Keep architecture checks in the backend gate.
- [x] Include the Python OpenAPI exporter and dependency inputs in contract filters. Check generated SQL in CI.
- [x] Separate API contracts, command wrappers and operational tests from legacy runtime translation tests.

## 7. Environments and secrets

- [x] Keep standalone API settings in `backend/.env.example`, local Compose templates in `infra/env/dev/` and interpolation defaults beside Compose. Move sample generation to `scripts/dev/sample.py`.
- [x] Use `scripts/secrets/fetch-dev-secrets.sh` for local passwords and secret staging. Delegate signing material to the backend generator. Remove obsolete CI generators.
- [x] Retain `runtime_config.py` for legacy settings and `validate_config.py` for backend validation. The deployed contract still contains legacy tracing and linkage settings.
- [ ] Migrate deployed AWS and Proxmox settings and secret provisioning together. Supply a distinct linkage KMS key and API signing material before retiring the translator. Never reuse the legacy linkage secret as a KMS key.

## 8. Auth0 and scheduled cleanup

- [x] Move the Auth0 Action, deployment instructions and offline tests to `infra/auth0/`. Replace the duplicate manifest with one settings list. Run tests with `just auth0` and in CI.
- [x] Install the shared service and timer from `infra/machine-images/definitions/app/host-assets/systemd/` on app hosts only. Leave scheduling disabled until retention and worker access are configured.
- [x] Remove the shell launcher. Run `python -m app.core.submission_cleanup` directly in the deployed backend image. Verify the worker with disposable databases.

## 9. Script boundaries and performance tooling

- [x] Keep startup safeguards in `scripts/dev/start-dev-stack.sh`. Use `just stop`, `just bootstrap` and `just sample` for simple commands.
- [x] Put sample loading and local user provisioning in `scripts/dev/sample-data/`. Keep Compose in `just provision-user`.
- [x] Use `just install-hooks` and move repository utilities to `tools/scripts/`.
- [x] Remove exporter wrappers. Keep the importable `backend/scripts` package for both exporters. Use `just openapi` and `just schema`.
- [x] Move the benchmark suite and its tests to `tools/api-performance/` with `just profile-api` and a separate CI test step.

## 10. Examples and obsolete data

- [x] Move `frontend-contracts.json` to `backend/tests/fixtures/` and retain coverage in `backend/tests/test_operational_contracts.py`.
- [x] Delete `backend/examples/` and its obsolete asyncpg examples.
- [x] Remove both unused v4 mock SQL files. `just sample both` publishes a survey and submits a response through the API.

## 11. Native package distribution

- [x] Retain the runtime wheel in `backend/packages/flowform-cache/`. Build with locked Rust dependencies before replacing the wheel.
- [x] Document versioning and supported platforms in the package README. Verify the locked wheel and run its tests in CI. Confirm the API image imports the package.
