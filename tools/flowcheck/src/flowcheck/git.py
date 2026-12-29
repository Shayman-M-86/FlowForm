"""Read Git baselines without touching the index, refs or working tree."""

import shutil
import subprocess
from collections import defaultdict, deque
from pathlib import Path

from flowcheck.model import Diagnostic, ordered

CONFIGS = {
    "pyproject.toml",
    "pyrightconfig.json",
    "ruff.toml",
    ".ruff.toml",
    "CLAUDE.md",
    "Claude.md",  # Historical Git baselines before the monorepo integration.
}


def same_inputs(first: Path, second: Path) -> bool:
    """Compare validated snapshots before constructing a second analysis."""

    def contents(root):
        paths = set((root / "app").rglob("*.py")) | {root / name for name in CONFIGS if (root / name).exists()}
        found = {}
        for path in paths:
            if path.is_symlink():
                raise ValueError(f"Refusing symlinked source: {path}")
            found[path.relative_to(root).as_posix()] = path.read_bytes()
        return found

    return contents(first) == contents(second)


def git(root: Path, *arguments: str) -> bytes:
    result = subprocess.run(["git", "-C", str(root), *arguments], capture_output=True)
    if result.returncode:
        raise ValueError(result.stderr.decode(errors="replace").strip())
    return result.stdout


def resolve_base(root: Path, base: str) -> str:
    return git(root, "rev-parse", "--verify", "--end-of-options", f"{base}^{{commit}}").decode().strip()


def snapshot(root: Path, revision: str | None, destination: Path) -> None:
    selected = []
    entries = git(root, "ls-files", "--stage", "-z") if revision is None else git(root, "ls-tree", "-rz", revision)
    for entry in entries.split(b"\0"):
        if not entry:
            continue
        metadata, raw_path = entry.split(b"\t", 1)
        path = raw_path.decode()
        if not ((path.startswith("app/") and path.endswith(".py")) or path in CONFIGS):
            continue
        if revision is None:
            mode, blob, stage = metadata.split()
            if stage != b"0":
                raise ValueError(f"Unmerged source in Git index: {path}")
            kind = b"blob"
        else:
            mode, kind, blob = metadata.split()
        if kind != b"blob" or mode not in {b"100644", b"100755"}:
            raise ValueError(f"Unsupported baseline source: {path}")
        selected.append((path, blob))
    if not selected:
        return
    # One batched read instead of a git process per file.
    output = subprocess.run(
        ["git", "-C", str(root), "cat-file", "--batch"],
        input=b"".join(blob + b"\n" for _, blob in selected),
        capture_output=True,
        check=True,
    ).stdout
    offset = 0
    for path, blob in selected:
        header_end = output.index(b"\n", offset)
        name, kind, size = output[offset:header_end].split()
        if name != blob or kind != b"blob":
            raise ValueError(f"Unexpected git object for {path}")
        start = header_end + 1
        offset = start + int(size) + 1  # content is followed by a newline
        target = destination / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(output[start : offset - 1])


def snapshot_worktree(root: Path, destination: Path) -> None:
    paths = git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard").split(b"\0")
    for raw_path in sorted(set(paths) - {b""}):
        path = raw_path.decode()
        if not ((path.startswith("app/") and path.endswith(".py")) or path in CONFIGS):
            continue
        source = root / path
        if source.is_symlink():
            raise ValueError(f"Refusing symlinked source: {path}")
        if not source.is_file():
            continue
        target = destination / path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)


def changed_paths(before, after) -> set[str]:
    old = {before.paths[module]: source for module, source in before.sources.items()}
    new = {after.paths[module]: source for module, source in after.sources.items()}
    paths = {path for path in old.keys() | new.keys() if old.get(path) != new.get(path)}
    for config in CONFIGS:
        old_path, new_path = before.root / config, after.root / config
        old_data = old_path.read_bytes() if old_path.exists() else None
        new_data = new_path.read_bytes() if new_path.exists() else None
        if old_data != new_data:
            paths.add(config)
    return paths


def rename_map(root: Path, revision: str, *, staged: bool = False) -> dict[str, str]:
    options = ["--cached"] if staged else []
    fields = git(root, "diff", "--name-status", "--relative", "-z", "--find-renames", *options, revision, "--", ".").split(b"\0")
    result = {}
    index = 0
    while index < len(fields) and fields[index]:
        status = fields[index].decode()
        index += 1
        if status.startswith(("R", "C")):
            old, new = fields[index : index + 2]
            if status.startswith("R"):
                result[old.decode()] = new.decode()
            index += 2
        else:
            index += 1
    return result


def compare(before: list[Diagnostic], after: list[Diagnostic], renames=None):
    """Match semantic anchors as a multiset, so line shifts don't regress."""
    renames = renames or {}
    remaining = defaultdict(deque)
    for finding in before:
        remaining[finding.identity(renames.get(finding.path))].append(finding)
    introduced, existing = [], []
    for finding in after:
        matches = remaining[finding.identity()]
        if matches:
            matches.popleft()
            existing.append(finding)
        else:
            introduced.append(finding)
    resolved = [finding for matches in remaining.values() for finding in matches]
    return {
        "introduced": ordered(introduced),
        "existing": ordered(existing),
        "resolved": ordered(resolved),
    }
