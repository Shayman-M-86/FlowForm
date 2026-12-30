"""Read-only API discovery from the checkout or an explicit live OpenAPI URL."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import httpx
import yaml
from fastmcp import FastMCP


def _fetch_spec() -> dict[str, Any]:
    url = os.getenv("FLOWFORM_SPEC_URL")
    if not url and (base := os.getenv("FLOWFORM_API_BASE_URL")):
        url = base.rstrip("/") + "/schema/openapi.json"
    if url:
        return httpx.get(url, timeout=5).raise_for_status().json()
    return yaml.safe_load((Path(__file__).resolve().parents[2] / "backend/openapi.yaml").read_text())


SPEC = _fetch_spec()
mcp = FastMCP("flowform-openapi-mcp")

HTTP_METHODS = {"get", "post", "put", "patch", "delete", "options", "head", "trace"}


def _is_internal_path(path: str) -> bool:
    return path.startswith(("/api/v1/health/", "/schema/")) or path == "/schema"


def _operation_summary(path: str, method: str, op: dict[str, Any]) -> dict[str, Any]:
    return {
        "method": method.upper(),
        "path": path,
        "operation_id": op.get("operationId"),
        "summary": op.get("summary"),
        "tags": op.get("tags", []),
    }


def _iter_operations(include_internal: bool = False) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for path, methods in SPEC.get("paths", {}).items():
        if not include_internal and _is_internal_path(path):
            continue
        if not isinstance(methods, dict):
            continue
        for method, op in methods.items():
            if method.lower() not in HTTP_METHODS or not isinstance(op, dict):
                continue
            out.append(
                {
                    **_operation_summary(path, method, op),
                    "_operation": op,
                }
            )
    return out


def _operation_not_found(
    operation_id: str | None,
    method: str | None,
    path: str | None,
    include_internal: bool,
) -> dict[str, Any]:
    return {
        "error": "Operation not found.",
        "lookup": {
            "operation_id": operation_id,
            "method": method.upper() if method else None,
            "path": path,
        },
        "available": [
            {k: v for k, v in item.items() if k != "_operation"}
            for item in _iter_operations(include_internal=include_internal)
        ],
    }


def _find_operation(
    operation_id: str | None = None,
    method: str | None = None,
    path: str | None = None,
    include_internal: bool = False,
) -> dict[str, Any] | None:
    if not operation_id and not (method and path):
        return None

    method_normalized = method.lower() if method else None
    for item in _iter_operations(include_internal=include_internal):
        op = item["_operation"]
        if operation_id and op.get("operationId") != operation_id:
            continue
        if method_normalized and item["method"].lower() != method_normalized:
            continue
        if path and item["path"] != path:
            continue
        return item
    return None


def _schema_name_from_ref(ref: str) -> str:
    return ref.rsplit("/", 1)[-1]


def _compact_schema(schema: Any) -> Any:
    if not isinstance(schema, dict):
        return schema
    if "$ref" in schema:
        return {"schema": _schema_name_from_ref(schema["$ref"]), "$ref": schema["$ref"]}
    if "anyOf" in schema:
        return {"anyOf": [_compact_schema(item) for item in schema["anyOf"]]}
    if "oneOf" in schema:
        return {"oneOf": [_compact_schema(item) for item in schema["oneOf"]]}
    if "allOf" in schema:
        return {"allOf": [_compact_schema(item) for item in schema["allOf"]]}
    out: dict[str, Any] = {}
    for key in ("type", "format", "enum", "const", "items", "properties", "required"):
        if key in schema:
            out[key] = _compact_schema(schema[key])
    return out or schema


def _collect_schema_refs(value: Any, refs: set[str] | None = None) -> set[str]:
    if refs is None:
        refs = set()
    if isinstance(value, dict):
        ref = value.get("$ref")
        if isinstance(ref, str):
            refs.add(_schema_name_from_ref(ref))
        for child in value.values():
            _collect_schema_refs(child, refs)
    elif isinstance(value, list):
        for child in value:
            _collect_schema_refs(child, refs)
    return refs


def _content_schemas(content: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(content, dict):
        return {}
    out: dict[str, Any] = {}
    for content_type, media in content.items():
        if not isinstance(media, dict):
            continue
        out[content_type] = _compact_schema(media.get("schema"))
    return out


def _format_responses(op: dict[str, Any], include_success: bool) -> list[dict[str, Any]]:
    responses = op.get("responses", {})
    if not isinstance(responses, dict):
        return []

    out: list[dict[str, Any]] = []
    for status, response in responses.items():
        is_success = str(status).startswith(("2", "3"))
        if is_success != include_success:
            continue
        if not isinstance(response, dict):
            continue
        out.append(
            {
                "status": status,
                "description": response.get("description"),
                "content": _content_schemas(response.get("content")),
            }
        )
    return out


# --- Custom tools --------------------------------------------------------


@mcp.tool()
def describe_schema(name: str) -> dict[str, Any]:
    """Return the JSON schema for a named component (Pydantic model).

    Use this to inspect request/response shapes before writing a hook or
    mock. Example names: "ProjectResponse", "CreateSurveyRequest".
    """
    schemas = SPEC.get("components", {}).get("schemas", {})
    if name not in schemas:
        available = sorted(schemas.keys())
        return {
            "error": f"Schema {name!r} not found.",
            "available": available,
        }
    return schemas[name]


@mcp.tool()
def list_endpoints(
    tag: str | None = None,
    method: str | None = None,
    include_internal: bool = False,
) -> list[dict[str, Any]]:
    """List API endpoints from the OpenAPI spec.

    Filter by OpenAPI tag and/or HTTP method. Internal health/schema routes
    are hidden unless include_internal=True.
    """
    method_normalized = method.lower() if method else None
    out: list[dict[str, Any]] = []
    for item in _iter_operations(include_internal=include_internal):
        if method_normalized and item["method"].lower() != method_normalized:
            continue
        if tag is not None and tag not in (item.get("tags") or []):
            continue
        out.append({k: v for k, v in item.items() if k != "_operation"})
    return out


@mcp.tool()
def find_endpoints(keyword: str, include_internal: bool = False) -> list[dict[str, Any]]:
    """Free-text search across operation IDs, summaries, paths, and tags.

    Case-insensitive substring match. Useful when you remember "publish"
    or "invite" but not the exact endpoint.
    """
    needle = keyword.lower()
    out: list[dict[str, Any]] = []
    for item in _iter_operations(include_internal=include_internal):
        searchable = " ".join(
            [
                item["path"],
                item["method"],
                item.get("operation_id") or "",
                item.get("summary") or "",
                " ".join(item.get("tags") or []),
            ]
        ).lower()
        if needle in searchable:
            out.append({k: v for k, v in item.items() if k != "_operation"})
    return out


@mcp.tool()
def describe_endpoint(
    operation_id: str | None = None,
    method: str | None = None,
    path: str | None = None,
    include_internal: bool = False,
) -> dict[str, Any]:
    """Describe one endpoint by operation_id or by method+path.

    Returns frontend-relevant contract details: parameters, request body,
    success responses, error responses, and referenced component schemas.
    """
    item = _find_operation(
        operation_id=operation_id,
        method=method,
        path=path,
        include_internal=include_internal,
    )
    if item is None:
        return _operation_not_found(operation_id, method, path, include_internal)

    op = item["_operation"]
    request_body = op.get("requestBody") if isinstance(op.get("requestBody"), dict) else None
    parameters = []
    for param in op.get("parameters", []) or []:
        if not isinstance(param, dict):
            continue
        parameters.append(
            {
                "name": param.get("name"),
                "in": param.get("in"),
                "required": param.get("required", False),
                "description": param.get("description"),
                "schema": _compact_schema(param.get("schema")),
            }
        )

    detail = {
        "endpoint": {k: v for k, v in item.items() if k != "_operation"},
        "parameters": parameters,
        "request_body": None,
        "success_responses": _format_responses(op, include_success=True),
        "error_responses": _format_responses(op, include_success=False),
        "referenced_schemas": sorted(_collect_schema_refs(op)),
    }

    if request_body is not None:
        detail["request_body"] = {
            "required": request_body.get("required", False),
            "content": _content_schemas(request_body.get("content")),
        }

    return detail


@mcp.tool()
def list_endpoint_errors(
    operation_id: str | None = None,
    method: str | None = None,
    path: str | None = None,
    include_internal: bool = False,
) -> dict[str, Any]:
    """List documented non-success responses for one endpoint.

    This reports only what the OpenAPI spec documents. If a route can raise
    extra errors that are not declared in the spec, this tool will not infer
    them.
    """
    item = _find_operation(
        operation_id=operation_id,
        method=method,
        path=path,
        include_internal=include_internal,
    )
    if item is None:
        return _operation_not_found(operation_id, method, path, include_internal)

    errors = _format_responses(item["_operation"], include_success=False)
    return {
        "endpoint": {k: v for k, v in item.items() if k != "_operation"},
        "documented_errors": errors,
        "note": None
        if errors
        else "No non-success responses are documented for this endpoint.",
    }


if __name__ == "__main__":
    mcp.run()
