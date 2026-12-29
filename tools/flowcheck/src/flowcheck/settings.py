"""Repository tool settings shared by the providers and the type server.

Kept free of project and provider imports so any module can use it without an
import cycle. Providers need only a source root, so they can start before parsing.
"""

import json
import sys
import tomllib
from pathlib import Path
from typing import Any


def tool_settings(root: Path, tool: str) -> dict[str, Any]:
    """``[tool.<tool>]`` from the analysed repository's pyproject.toml."""
    pyproject = root / "pyproject.toml"
    if not pyproject.exists():
        return {}
    return tomllib.loads(pyproject.read_text()).get("tool", {}).get(tool, {})


def pyrefly_environment(root: Path) -> str:
    """Pyrefly settings shared by the provider and the type server: the
    repository's import roots and the interpreter running flowcheck."""
    search = tool_settings(root, "pyrefly").get("search-path", ["."])
    # JSON strings and arrays are valid TOML values.
    return "\n".join(
        [
            f"search-path = {json.dumps([str(root / item) for item in search])}",
            f"python-interpreter-path = {json.dumps(sys.executable)}",
            "",
        ]
    )
