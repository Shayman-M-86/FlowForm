#!/usr/bin/env bash
# Build the portable wheel that the FlowForm API installs, then refresh the API's
# lock and environment. Requires cargo on PATH and uv; zig is fetched by uvx.
set -euo pipefail

package="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(cd "$package/../.." && pwd)"

command -v cargo >/dev/null || { echo "cargo not found on PATH (install Rust via rustup)" >&2; exit 1; }

rm -f "$package"/wheels/*.whl
# zig links against an old glibc so the wheel runs on any glibc >= 2.28 distro
# (Debian 10+, Ubuntu 20.04+, RHEL 8+), not just the build machine.
uvx --with ziglang 'maturin>=1.9,<2' build \
  --manifest-path "$package/Cargo.toml" \
  --release --strip --zig --compatibility manylinux_2_28 \
  --interpreter "$(uv python find 3.15)" \
  --out "$package/wheels"

# The wheel filename is unchanged across rebuilds of 0.1.0, so force uv to
# re-hash it and reinstall it.
cd "$root"
uv lock --upgrade-package flowform-cache --refresh-package flowform-cache
uv sync --reinstall-package flowform-cache
ls -l "$package"/wheels/*.whl
