"""Repository tool settings shared by the providers and the type server.

Kept free of project and provider imports so any module can use it without an
import cycle. ``project`` is anything with a ``root`` path.
"""

import json
import sys
import tomllib
from typing import Any


def tool_settings(project, tool: str) -> dict[str, Any]:
    """``[tool.<tool>]`` from the analysed repository's pyproject.toml."""
    pyproject = project.root / "pyproject.toml"
    if not pyproject.exists():
        return {}
    return tomllib.loads(pyproject.read_text()).get("tool", {}).get(tool, {})


def pyrefly_environment(project) -> str:
    """Pyrefly settings shared by the provider and the type server: the
    repository's import roots and the interpreter running flowcheck."""
    search = tool_settings(project, "pyrefly").get("search-path", ["."])
    # JSON strings and arrays are valid TOML values.
    return "\n".join(
        [
            f"search-path = {json.dumps([str(project.root / item) for item in search])}",
            f"python-interpreter-path = {json.dumps(sys.executable)}",
            "",
        ]
    )
