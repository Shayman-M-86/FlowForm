#!/usr/bin/env bash
# Build the portable wheel that the FlowForm API installs, then refresh the API's
# lock and environment. Requires cargo on PATH and uv; zig is fetched by uvx.
set -euo pipefail

package="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(cd "$package/../.." && pwd)"

command -v cargo >/dev/null || { echo "cargo not found on PATH (install Rust via rustup)" >&2; exit 1; }

cd "$package"
[[ "$(uname -sm)" == "Linux x86_64" ]] || { echo "Build on Linux x86-64" >&2; exit 1; }
out="$(mktemp -d)"
trap 'rm -rf "$out"' EXIT
# zig links against an old glibc so the wheel runs on any glibc >= 2.28 distro
# (Debian 10+, Ubuntu 20.04+, RHEL 8+), not just the build machine.
uvx --with ziglang 'maturin>=1.9,<2' build \
  --manifest-path "$package/Cargo.toml" \
  --locked --release --strip --zig --compatibility manylinux_2_28 \
  --interpreter "$(uv python find 3.15)" \
  --out "$out"

cd "$root"
wheel="$(uv run --no-project --python 3.15 python -c 'import tomllib; print(tomllib.load(open("pyproject.toml", "rb"))["tool"]["uv"]["sources"]["flowform-cache"]["path"])')"
[[ -f "$out/${wheel##*/}" ]] || { echo "Update the backend wheel path in pyproject.toml" >&2; exit 1; }
mv "$out/${wheel##*/}" "$wheel"
uv lock --refresh-package flowform-cache --upgrade-package flowform-cache
uv sync --locked --reinstall-package flowform-cache
find "$package/wheels" -name 'flowform_cache-*-cp315-cp315-manylinux_2_28_x86_64.whl' ! -name "${wheel##*/}" -delete
