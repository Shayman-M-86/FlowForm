"""Export the real route contracts without settings, clients or application startup.

The schema-only application supplies inert providers for explicitly injected
parameters. It constructs no services, engines or external clients, and is never
served. Tests compare its complete schema with the runtime application's schema.
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import yaml
from litestar import Litestar
from litestar.di import Provide
from litestar.plugins.pydantic import PydanticPlugin
from litestar.routes import HTTPRoute
from litestar.serialization import encode_json

from app.api.openapi import RouteDocumentation
from app.api.routers import routers
from app.core.factory_functions import openapi_config

DEFAULT_OUTPUT = Path(__file__).resolve().parents[1] / "openapi.yaml"


def unavailable_provider() -> Provide:
    # Each DI key needs its own callable: Litestar refuses one provider under
    # multiple names. These are declarations only, never runtime dependencies.
    def unavailable() -> None:
        raise RuntimeError("The OpenAPI exporter cannot execute application dependencies.")

    return Provide(unavailable, sync_to_thread=False)


def build_schema() -> dict[str, Any]:
    dependency_names = {
        name
        for router in routers
        for route in router.routes
        if isinstance(route, HTTPRoute)
        for handler in route.route_handlers
        for name, parameter in handler.parsed_fn_signature.parameters.items()
        if parameter.is_di_field
    }
    app = Litestar(
        route_handlers=routers,
        dependencies={name: unavailable_provider() for name in sorted(dependency_names)},
        plugins=[PydanticPlugin(prefer_alias=True), RouteDocumentation()],
        openapi_config=openapi_config(),
        logging_config=None,
    )
    # Use the HTTP renderer's serializer for values such as schema frozensets.
    return json.loads(encode_json(app.openapi_schema.to_schema()))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", "-o", type=Path, default=DEFAULT_OUTPUT, help="OpenAPI YAML destination (default: repository openapi.yaml).")
    parser.add_argument("--check", action="store_true", help="Check for drift without writing; exit 1 if missing or different.")
    args = parser.parse_args(sys.argv[2:] if sys.argv[1:2] == ["--"] else None)
    rendered = yaml.safe_dump(build_schema(), sort_keys=True, allow_unicode=True, width=120)
    if args.check:
        if not args.output.is_file():
            print(f"{args.output} does not exist. Run just openapi to generate it.", file=sys.stderr)
            return 1
        if args.output.read_text(encoding="utf-8") != rendered:
            print(f"{args.output} is out of date. Run just openapi to regenerate.", file=sys.stderr)
            return 1
        print(f"{args.output} is up to date.")
        return 0
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(rendered, encoding="utf-8")
    print(f"Wrote OpenAPI spec to {args.output}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
