# FlowForm Dev MCP Server

An MCP server that wraps the FlowForm backend OpenAPI spec, intended for use
inside Claude Code while developing the Studio frontend.

## What you get

- **Compact custom tools** for navigating the committed OpenAPI spec without
  exposing every endpoint as a separate MCP tool.
- **Endpoint discovery**:
  - `list_endpoints(tag, method, include_internal)` — list API endpoints.
  - `find_endpoints(keyword, include_internal)` — free-text search across
    operation IDs, summaries, paths, and tags.
- **Endpoint details**:
  - `describe_endpoint(operation_id, method, path, include_internal)` — inspect
    params, request body, responses, and referenced schemas.
  - `list_endpoint_errors(operation_id, method, path, include_internal)` — list
    documented non-success responses for one route.
- **Schema lookup**:
  - `describe_schema(name)` — return the JSON schema for a component.
- **Filtered surface** — health/schema routes are hidden from discovery
  unless `include_internal=true`.

## Discovery

Run `bash tools/mcp/run.sh tools` from the checkout with uv installed.
The server reads `backend/openapi.yaml` once at startup. Run `just generate`
and restart it after changing the API. Discovery makes no application calls
and needs no login.

For a running Litestar instance set `FLOWFORM_API_BASE_URL=http://localhost:5000`
in the environment or `tools/mcp/.env`. The server reads `/schema/openapi.json`.
An explicit `FLOWFORM_SPEC_URL` takes precedence. A failed live request stops
startup so stale local data cannot be mistaken for the live contract.
