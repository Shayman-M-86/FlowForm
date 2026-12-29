"""Check the wheel shipped to the API against its source and lockfile."""

import hashlib
import tomllib
from importlib.metadata import version
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1]
BACKEND = PACKAGE.parents[1]


def test_backend_wheel():
    release = tomllib.loads((PACKAGE / "Cargo.toml").read_text())["package"]["version"]
    assert tomllib.loads((PACKAGE / "pyproject.toml").read_text())["project"]["version"] == release
    assert version("flowform-cache") == release
    wheel = PACKAGE / "wheels" / f"flowform_cache-{release}-cp315-cp315-manylinux_2_28_x86_64.whl"
    assert list(wheel.parent.glob("*.whl")) == [wheel]
    lock = tomllib.loads((BACKEND / "uv.lock").read_text())
    cache = next(entry for entry in lock["package"] if entry["name"] == "flowform-cache")
    assert cache["source"]["path"] == wheel.relative_to(BACKEND).as_posix()
    assert cache["wheels"][0]["hash"] == "sha256:" + hashlib.sha256(wheel.read_bytes()).hexdigest()
