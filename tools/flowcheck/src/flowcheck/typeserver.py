"""Inferred types from a private Pyrefly type server (Type Server Protocol).

Astroid knows a type when it is annotated or constructed nearby. For anything
else -- an alias, a loop variable, a call result, an attribute -- a check can
ask the type server what Pyrefly infers:

    if ctx.types.symbols(receiver) & vocabulary.ASYNC_SESSIONS:
        ...

Each ``Project`` owns one server for its own snapshot root, started on the
first query and stopped with the project, so ``diff`` asks each revision about
its own code. Answers are qualified names, matching ``vocabulary`` and
``architecture`` symbols. ``None`` (or an empty set) means the type is unknown;
checks must stay correct, only less precise, when that happens. A server that
cannot start or stops answering is an analysis error, never a silent miss.

Protocol: https://github.com/microsoft/pylance-release/tree/main/docs/tsp
"""

import json
import os
import select
import subprocess
import sys
import tempfile
import threading
import weakref
from contextvars import copy_context
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote, urlparse

from astroid import nodes

from flowcheck.settings import pyrefly_environment
from flowcheck.timing import timed

if TYPE_CHECKING:
    from flowcheck.project import Project

SUPPORTED_PROTOCOL = "0.4."  # 0.x minor versions may break the wire format
TIMEOUT = 60  # seconds for any single response
SNAPSHOT_EXPIRED = -32802  # ServerCancelled: re-read the snapshot and retry
# TypeKind values from the protocol, by the names checks see.
KINDS = {
    0: "builtin",
    1: "declared",
    2: "function",
    3: "class",
    4: "union",
    5: "module",
    6: "typevar",
    7: "overloaded",
    8: "synthesized",
    10: "overload-result",
}
REFERENCE = 9  # TypeReference: points at an earlier type in the same response
INSTANCE = 1 << 1  # TypeFlags.Instance
NONE_TYPES = frozenset({"types.NoneType", "builtins.NoneType", "_typeshed.NoneType"})


@dataclass(frozen=True)
class InferredType:
    """A simplified TSP type: enough to match vocabulary symbols."""

    kind: str  # see KINDS
    name: str  # qualified name; for kind "builtin": any, unknown, never, ...
    args: tuple[InferredType, ...] = ()  # type arguments, or union members
    instance: bool = False
    literal: Any = None

    def members(self) -> tuple[InferredType, ...]:
        return self.args if self.kind == "union" else (self,)

    def symbols(self) -> frozenset[str]:
        """Qualified class names of the instances this may be, ``None`` excluded."""
        return frozenset(member.name for member in self.members() if member.kind == "class" and member.instance and member.name not in NONE_TYPES)


class TypeServer:
    def __init__(self, project: Project):
        self.project = project
        self._process: subprocess.Popen | None = None
        self._buffer = b""
        self._next_id = 0
        self._snapshot = 0
        self._search: list[Path] = []
        self._memo: dict[int, InferredType | None] = {}
        self._closer = None
        self._starting: threading.Thread | None = None
        self._failure: Exception | None = None
        self.dependency_files: set[Path] = set()

    # Queries -------------------------------------------------------------------

    def of(self, node: nodes.NodeNG) -> InferredType | None:
        """The type Pyrefly infers for an expression, or None when unknown."""
        if id(node) not in self._memo:
            self._memo[id(node)] = self._query(node)
        return self._memo[id(node)]

    def symbols(self, node: nodes.NodeNG) -> frozenset[str]:
        inferred = self.of(node)
        return inferred.symbols() if inferred else frozenset()

    def prepare(self) -> None:
        """Start the server in the background; the first query waits for it.

        Pyrefly then checks the project in its own process while flowcheck
        builds its semantic model, instead of the first queries waiting.
        """
        if self._process is None and self._starting is None:
            self._starting = threading.Thread(target=copy_context().run, args=(self._launch_safely,), daemon=True)
            self._starting.start()

    @timed("types.close")
    def close(self) -> None:
        """Stop the server; a later query starts a fresh one."""
        self._join()
        self._failure = None
        if self._closer is not None:
            self._closer()
        self._process, self._closer, self._buffer = None, None, b""

    # Protocol ------------------------------------------------------------------

    @timed("types.query")
    def _query(self, node) -> InferredType | None:
        location = self._location(node)
        if location is None:
            return None
        self._start()
        for attempt in range(2):
            response = self._request(
                "typeServer/getComputedType",
                {"arg": location, "snapshot": self._snapshot},
            )
            error = response.get("error")
            if error and error.get("code") == SNAPSHOT_EXPIRED and not attempt:
                self._snapshot = self._result("typeServer/getSnapshot")
                continue
            if error:
                raise ValueError(f"Type server error: {error.get('message', error)}")
            return self._parse(response.get("result"), {})
        return None

    def _location(self, node) -> dict | None:
        module = node.root().name
        if module not in self.project.paths or node.end_lineno is None:
            return None
        lines = self.project.sources[module].splitlines()
        path = self.project.root / self.project.paths[module]

        def position(line: int, offset: int) -> dict:
            # Astroid offsets count UTF-8 bytes; LSP positions count UTF-16 units.
            prefix = lines[line - 1].encode()[:offset].decode(errors="ignore")
            units = len(prefix.encode("utf-16-le")) // 2
            return {"line": line - 1, "character": units}

        return {
            "uri": path.resolve().as_uri(),
            "range": {
                "start": position(node.lineno, node.col_offset or 0),
                "end": position(node.end_lineno, node.end_col_offset or 0),
            },
        }

    def _start(self) -> None:
        self._join()
        if self._failure is not None:
            raise self._failure
        if self._process is None:
            self._launch()

    def _join(self) -> None:
        if self._starting is not None:
            self._starting.join()
            self._starting = None

    def _launch_safely(self) -> None:
        try:
            self._launch()
        except Exception as exc:  # re-raised on the first query
            self._failure = exc

    @timed("types.start")
    def _launch(self) -> None:
        directory = tempfile.TemporaryDirectory(prefix="flowcheck-typeserver-")
        config = Path(directory.name) / "pyrefly.toml"
        config.write_text(pyrefly_environment(self.project.root))
        try:
            self._process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "pyrefly",
                    "tsp",
                    "--config",
                    str(config),
                    "--indexing-mode",
                    "none",
                ],
                cwd=self.project.root,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
        except OSError as exc:
            directory.cleanup()
            raise ValueError(f"Type server could not start: {exc}") from exc
        self._closer = weakref.finalize(self, stop, self._process, directory)
        root = self.project.root.resolve().as_uri()
        self._result(
            "initialize",
            {
                "processId": os.getpid(),
                "rootUri": root,
                "workspaceFolders": [{"uri": root, "name": "flowcheck"}],
                "capabilities": {},
            },
        )
        self._send({"jsonrpc": "2.0", "method": "initialized", "params": {}})
        version = self._result("typeServer/getSupportedProtocolVersion")
        if not str(version).startswith(SUPPORTED_PROTOCOL):
            raise ValueError(f"Type server speaks TSP {version}; flowcheck supports {SUPPORTED_PROTOCOL}x. Update flowcheck's type server client.")
        # Opening every file lets the server check them together (about 4x
        # faster than on demand) and pins its view to the sources flowcheck
        # parsed, rather than whatever is on disk later.
        for module, relative in self.project.paths.items():
            self._send(
                {
                    "jsonrpc": "2.0",
                    "method": "textDocument/didOpen",
                    "params": {
                        "textDocument": {
                            "uri": (self.project.root / relative).resolve().as_uri(),
                            "languageId": "python",
                            "version": 1,
                            "text": self.project.sources[module],
                        }
                    },
                }
            )
        self._snapshot = self._result("typeServer/getSnapshot")
        paths = self._result(
            "typeServer/getPythonSearchPaths",
            {"fromUri": root, "snapshot": self._snapshot},
        )
        # Longest first, so a nested root wins over the root containing it.
        self._search = sorted(
            (file_path(uri) for uri in paths or ()),
            key=lambda path: len(path.parts),
            reverse=True,
        )

    def _result(self, method: str, params: dict | None = None) -> Any:
        response = self._request(method, params)
        if "error" in response:
            raise ValueError(f"Type server error in {method}: {response['error']}")
        return response.get("result")

    def _request(self, method: str, params: dict | None) -> dict:
        self._next_id += 1
        message: dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": self._next_id,
            "method": method,
        }
        if params is not None:
            message["params"] = params
        self._send(message)
        while True:
            incoming = self._receive()
            if "method" not in incoming:
                if incoming.get("id") == self._next_id:
                    return incoming
                continue
            if "id" in incoming:  # a server request (e.g. configuration)
                self._send({"jsonrpc": "2.0", "id": incoming["id"], "result": None})
            elif incoming["method"] == "typeServer/snapshotChanged":
                self._snapshot = incoming["params"]["new"]

    def _send(self, message: dict) -> None:
        if self._process is None or self._process.stdin is None:
            raise ValueError("Type server is not running.")
        body = json.dumps(message).encode()
        try:
            self._process.stdin.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
            self._process.stdin.flush()
        except OSError as exc:
            raise ValueError("Type server stopped unexpectedly.") from exc

    def _receive(self) -> dict:
        header = self._read_until(b"\r\n\r\n")
        length = next(int(line.split(b":", 1)[1]) for line in header.split(b"\r\n") if line.lower().startswith(b"content-length:"))
        while len(self._buffer) < length:
            self._fill()
        body, self._buffer = self._buffer[:length], self._buffer[length:]
        return json.loads(body)

    def _read_until(self, marker: bytes) -> bytes:
        while marker not in self._buffer:
            self._fill()
        head, self._buffer = self._buffer.split(marker, 1)
        return head

    def _fill(self) -> None:
        if self._process is None or self._process.stdout is None:
            raise ValueError("Type server is not running.")
        stream = self._process.stdout
        ready, _, _ = select.select([stream], [], [], TIMEOUT)
        if not ready:
            raise ValueError(f"Type server did not answer within {TIMEOUT}s.")
        chunk = os.read(stream.fileno(), 65536)
        if not chunk:
            raise ValueError("Type server stopped unexpectedly.")
        self._buffer += chunk

    # Types -----------------------------------------------------------------------

    def _parse(self, data, seen: dict[int, InferredType]) -> InferredType | None:
        if not data:
            return None
        if data.get("kind") == REFERENCE:
            return seen.get(data.get("typeReferenceId"))
        kind = KINDS.get(data.get("kind"), "other")
        if kind == "builtin":
            name = data.get("name", "unknown")
        elif kind == "module":
            name = data.get("moduleName", "")
        else:
            name = self._qualified(data.get("declaration"))
        members = data.get("subTypes") if kind == "union" else data.get("typeArgs")
        parsed = InferredType(
            kind=kind,
            name=name,
            args=tuple(item for item in (self._parse(m, seen) for m in members or ()) if item),
            instance=bool(data.get("flags", 0) & INSTANCE),
            literal=data.get("literalValue"),
        )
        seen[data.get("id")] = parsed
        return parsed

    def _qualified(self, declaration) -> str:
        """``module.name`` from a declaration's file and name."""
        if not declaration or not declaration.get("name"):
            return ""
        node = declaration.get("node") or {}
        uri = node.get("uri") or declaration.get("uri")
        if not uri:
            return declaration["name"]
        path = file_path(uri)
        if not path.is_relative_to(self.project.root / "app"):
            self.dependency_files.add(path)
        module = next(
            (module_name(path.relative_to(root)) for root in self._search if path.is_relative_to(root)),
            "",
        )
        return f"{module}.{declaration['name']}" if module else declaration["name"]


def file_path(uri: str) -> Path:
    return Path(unquote(urlparse(uri).path))


def module_name(relative: Path) -> str:
    parts = list(relative.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    if parts:
        parts[0] = parts[0].removesuffix("-stubs")
    return ".".join(parts)


def stop(process: subprocess.Popen, directory: tempfile.TemporaryDirectory) -> None:
    """Shut the server down; runs once, on close, collection or interpreter exit."""
    try:
        if process.poll() is None and process.stdin:
            process.stdin.close()  # end of input: the server exits
            process.wait(timeout=5)
    except OSError, subprocess.TimeoutExpired:
        process.kill()
        process.wait()
    finally:
        if process.stdout:
            process.stdout.close()
        directory.cleanup()
