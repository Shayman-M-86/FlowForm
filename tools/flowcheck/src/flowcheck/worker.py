"""Bounded editor worker: one JSON request and response per line on stdio.

Each request builds a fresh application snapshot. Dependency ASTs stay warm;
application inference is discarded. Configuration, implementation, interpreter,
or loaded dependency changes request a restart before any analysis is run.
"""

import argparse
import gc
import hashlib
import json
import subprocess
import sys
import threading
from contextlib import redirect_stdout
from pathlib import Path
from queue import Empty, Queue

import astroid

from flowcheck import git, inference, providers
from flowcheck.cli import report
from flowcheck.project import analysis_root

PROTOCOL_VERSION = 1
MAX_REQUESTS = 20
IDLE_TIMEOUT = 60.0


def dependency_files() -> set[Path]:
    return {
        Path(module.file)
        for name, module in astroid.MANAGER.astroid_cache.items()
        if name != "app" and not name.startswith("app.") and module.file and module.file.endswith((".py", ".pyi"))
    }


def file_stamp(path: Path) -> bytes:
    try:
        return hashlib.sha256(path.read_bytes()).digest()
    except FileNotFoundError:
        return b"missing"


def environment_stamp(root: Path) -> bytes:
    """Content hashes for mutable configuration and already cached code."""
    implementation = Path(__file__).parent
    paths = {root / name for name in {*git.CONFIGS, "uv.lock"}}
    paths.update(path for path in implementation.rglob("*") if path.suffix in {".py", ".toml"})
    paths.add(Path(sys.executable))
    for entry in sys.path:
        directory = Path(entry)
        if directory.name in {"site-packages", "dist-packages"}:
            paths.update(directory.glob("*.dist-info/METADATA"))
    digest = hashlib.sha256()
    for path in sorted(paths):
        digest.update(str(path).encode())
        digest.update(file_stamp(path))
    return digest.digest()


def read_requests(stream, pending: Queue) -> None:
    while True:
        line = stream.readline(4097)
        pending.put(line)
        if not line or len(line) > 4096:
            return


def serve(root: Path, selected: list[str], max_requests: int = MAX_REQUESTS, idle_timeout: float = IDLE_TIMEOUT) -> None:
    pending: Queue[str] = Queue(maxsize=1)
    threading.Thread(target=read_requests, args=(sys.stdin, pending), daemon=True).start()
    stamp = environment_stamp(root)
    dependencies: dict[Path, bytes] = {}
    for index in range(max_requests):
        try:
            line = pending.get(timeout=idle_timeout)
        except Empty:
            return
        if not line:
            return
        identifier = None
        recycle = index == max_requests - 1
        try:
            if len(line) > 4096:
                raise ValueError("Worker request is too large")
            request = json.loads(line)
            if not isinstance(request, dict) or type(request.get("id")) is not int or type(request.get("timings", False)) is not bool:
                raise ValueError("Expected a request with an integer id and optional boolean timings")
            identifier = request["id"]
            if environment_stamp(root) != stamp or any(file_stamp(path) != value for path, value in dependencies.items()):
                print(json.dumps({"protocol_version": PROTOCOL_VERSION, "id": identifier, "restart": True}), flush=True)
                return
            with redirect_stdout(sys.stderr):
                result, code = report(root, "check", "HEAD", selected, timings=request.get("timings", False), incremental_check=True)
                result.pop("repository_model", None)  # the editor protocol carries findings, not CLI cache statistics
        except (ValueError, OSError, subprocess.SubprocessError, RuntimeError) as exc:
            result, code = {"schema_version": 1, "error": str(exc)}, 2
        print(
            json.dumps({"protocol_version": PROTOCOL_VERSION, "id": identifier, "exit_code": code, "report": result, "recycle": recycle}),
            flush=True,
        )
        inference.reset()
        if index % 5 == 4:
            gc.collect()
        for path in dependency_files() - dependencies.keys():
            dependencies[path] = file_stamp(path)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Flowcheck's retained editor worker (JSON lines over stdio)")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--providers", default="none")
    parser.add_argument("--max-requests", type=int, default=MAX_REQUESTS)
    parser.add_argument("--idle-timeout", type=float, default=IDLE_TIMEOUT)
    arguments = parser.parse_args(argv)
    selected = [] if arguments.providers == "none" else list(dict.fromkeys(arguments.providers.split(",")))
    if set(selected) - providers.PROVIDERS.keys():
        parser.error("Unknown providers")
    if not 1 <= arguments.max_requests <= 1000 or not 0 < arguments.idle_timeout <= 3600:
        parser.error("Worker limits must be positive (at most 1000 requests and 3600 idle seconds)")
    serve(analysis_root(arguments.root), selected, arguments.max_requests, arguments.idle_timeout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
