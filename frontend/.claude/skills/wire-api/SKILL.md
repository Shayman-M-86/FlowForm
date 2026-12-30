---
name: wire-api
description: Connect Studio hooks to the Litestar API and refresh generated contracts.
---

From the repository root run `just generate` after backend contract changes.
Read the exact method, path and parameters in `backend/openapi.yaml` or the
OpenAPI MCP server. Studio uses `/api/v1/account/profile` and
`/api/v1/projects/{project_id}/surveys`, for example.

Follow `frontend/apps/studio-app/AGENTS.md` and `src/api/hooks/HOOKS.md`
inside Studio. Extend the owning domain hook, such as `me.ts` or `surveys.ts`.
Infer types from `src/api/generated/schema.ts`. Leave headers to client middleware.
Check query keys, mutation invalidation and errors, run the affected tests and
verify generated output with `just contracts`.
