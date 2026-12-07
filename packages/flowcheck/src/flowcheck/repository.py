"""Transactional repository knowledge, without source-file copies or AST storage.

One writer publishes a complete revision. Failed or interrupted analysis leaves
the previous revision intact; readers never see a partly updated graph.
"""

import ast
import hashlib
import json
import sqlite3
import sys
from dataclasses import asdict
from importlib.metadata import distributions
from pathlib import Path
from types import CodeType

import astroid
import grimp
from complexipy import code_complexity

from flowcheck import git, providers, registry, timing
from flowcheck.model import Diagnostic
from flowcheck.semantic import contracts
from flowcheck.size import measure
from flowcheck.typeserver import TypeServer

SCHEMA = 2
TABLES = ("metadata", "files", "imports", "symbols", "relationships", "facts", "rule_results", "reports", "dependencies")
DDL = """
CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS files (path TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, facts TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS imports (source TEXT, target TEXT, line INTEGER, detail TEXT);
CREATE TABLE IF NOT EXISTS symbols (name TEXT PRIMARY KEY, path TEXT NOT NULL, facts TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS relationships (kind TEXT, source TEXT, target TEXT, path TEXT, line INTEGER, facts TEXT);
CREATE TABLE IF NOT EXISTS facts (kind TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS rule_results (rule TEXT, owner TEXT, fingerprint TEXT, reports TEXT, PRIMARY KEY(rule, owner));
CREATE TABLE IF NOT EXISTS reports (selection TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS dependencies (path TEXT PRIMARY KEY, fingerprint TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS relationships_target ON relationships(target);
CREATE INDEX IF NOT EXISTS imports_target ON imports(target);
"""


def encoded(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def digest(value) -> str:
    return hashlib.sha256(encoded(value).encode()).hexdigest()


def file_digest(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except FileNotFoundError:
        return "missing"


def code_digest(code: CodeType) -> str:
    # marshal's reference flags can vary with object reference counts during
    # execution. Fingerprint immutable code fields instead.
    def constant(value):
        if isinstance(value, CodeType):
            return code_digest(value)
        if isinstance(value, tuple):
            return [constant(item) for item in value]
        if isinstance(value, frozenset):
            return sorted(encoded(constant(item)) for item in value)
        return repr(value)

    return digest(
        (
            code.co_code.hex(),
            [constant(value) for value in code.co_consts],
            code.co_names,
            code.co_varnames,
            code.co_freevars,
            code.co_cellvars,
            code.co_argcount,
            code.co_posonlyargcount,
            code.co_kwonlyargcount,
            code.co_flags,
            code.co_exceptiontable.hex(),
        )
    )


def environment(root: Path) -> str:
    """Configuration, analyzer implementation, interpreter and installed packages."""
    implementation = Path(__file__).parent
    paths = {root / name for name in {*git.CONFIGS, "uv.lock"}}
    paths.update(p for p in implementation.rglob("*") if p.suffix in {".py", ".toml"})
    packages = sorted((d.metadata["Name"], d.version, digest(d.read_text("RECORD"))) for d in distributions())
    rules = [{**r.to_dict(), "inputs": r.inputs, "scope": r.scope} for r in registry.rules().values()]
    functions = [check.function for check in registry.checks()]
    functions += [function for pair in providers.PROVIDERS.values() for function in pair]
    functions += [TypeServer._query, TypeServer.prepare]
    implementations = [
        code_digest(code) if isinstance(code := getattr(function, "__code__", None), CodeType) else repr(function) for function in functions
    ]
    return digest(
        {
            "root": str(root),
            "python": sys.version,
            "interpreter": str(Path(sys.executable).resolve()),
            "search_path": sys.path,
            "files": [(str(p), file_digest(p)) for p in sorted(paths)],
            "packages": packages,
            "rules": rules,
            "implementations": implementations,
            "contracts": contracts.SECURITY_CONTRACTS,
        }
    )


@timing.timed("index.scan")
def scan(root: Path) -> dict[str, str]:
    if not (root / "app/__init__.py").is_file():
        raise ValueError(f"{root}: expected FlowForm's app/__init__.py")
    found = {}
    for path in sorted((root / "app").rglob("*.py")):
        if path.is_symlink():
            raise ValueError(f"Refusing symlinked source: {path}")
        found[path.relative_to(root).as_posix()] = file_digest(path)
    return found


@timing.timed("index.extract")
def extract(root: Path, path: str) -> dict:
    source = (root / path).read_text(encoding="utf-8-sig")
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        raise ValueError(f"{path}: {exc}") from exc
    module = path[:-3].replace("/", ".").removesuffix(".__init__")
    symbols = []

    def declarations(node, prefix):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            name = f"{prefix}.{node.name}"
            if isinstance(node, ast.ClassDef):
                signature = [ast.dump(b) for b in node.bases] + [ast.dump(k) for k in node.keywords]
                detail = {"bases": [ast.unparse(b) for b in node.bases]}
            else:
                signature = [ast.dump(node.args), ast.dump(node.returns) if node.returns else None]
                arguments = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
                arguments += [a for a in (node.args.vararg, node.args.kwarg) if a is not None]
                detail = {
                    "parameters": [{"name": a.arg, "annotation": ast.unparse(a.annotation) if a.annotation else None} for a in arguments],
                    "returns": ast.unparse(node.returns) if node.returns else None,
                }
            signature += [ast.dump(d) for d in node.decorator_list] + [ast.dump(p) for p in node.type_params]
            symbols.append(
                {
                    "name": name,
                    "kind": type(node).__name__,
                    "line": node.lineno,
                    "end_line": node.end_lineno,
                    "signature": digest(signature),
                    **detail,
                }
            )
            prefix = name
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.TypeAlias)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target if isinstance(node, ast.AnnAssign) else node.name]
            for target in targets:
                if isinstance(target, ast.Name):
                    symbols.append(
                        {"name": f"{prefix}.{target.id}", "kind": type(node).__name__, "line": node.lineno, "value": digest(ast.dump(node))}
                    )
        for child in ast.iter_child_nodes(node):
            declarations(child, prefix)

    declarations(tree, module)
    imports = [ast.dump(n, include_attributes=True) for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))]
    return {
        "module": module,
        "semantic": digest(ast.dump(tree)),
        "imports": digest(imports),
        "symbols": symbols,
        "tokens": measure(source).tokens,
        "complexity": code_complexity(source).complexity,
    }


class RepositoryModel:
    def __init__(self, root: Path, *, full: bool = False):
        self.root = root.resolve()
        self.path = self.root / ".flowcheck/index.sqlite"
        self.full = full
        self.connection: sqlite3.Connection | None = None
        self.evaluated = 0
        self.units_evaluated = 0
        self.reused = 0
        self.published = False

    @property
    def db(self) -> sqlite3.Connection:
        if self.connection is None:
            raise RuntimeError("Repository index is not open")
        return self.connection

    def __enter__(self):
        if self.path.parent.is_symlink() or self.path.is_symlink():
            raise ValueError("Refusing a symlinked FlowCheck index")
        self.path.parent.mkdir(exist_ok=True)
        try:
            self.connection = sqlite3.connect(self.path, isolation_level=None, timeout=30)
            try:
                version = self.db.execute("PRAGMA user_version").fetchone()[0]
            except sqlite3.DatabaseError as exc:
                if not self.full or exc.sqlite_errorcode not in {sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB}:
                    raise
                self.db.close()
                self.path.unlink()
                self.connection = sqlite3.connect(self.path, isolation_level=None, timeout=30)
                version = 0
            self.db.execute("BEGIN IMMEDIATE")
            version = self.db.execute("PRAGMA user_version").fetchone()[0]
            if version != SCHEMA:
                for table in TABLES:
                    self.db.execute(f"DROP TABLE IF EXISTS {table}")
                self.db.execute(f"PRAGMA user_version={SCHEMA}")
            for statement in DDL.split(";"):
                if statement.strip():
                    self.db.execute(statement)
            self.refresh()
            return self
        except BaseException:
            if self.connection is not None:
                self.connection.close()
            raise

    def __exit__(self, exc_type, exc, traceback):
        try:
            self.db.execute("ROLLBACK" if exc_type or not self.published else "COMMIT")
        finally:
            self.db.close()

    def refresh(self):
        self.environment = environment(self.root)
        stored = dict(self.db.execute("SELECT key, value FROM metadata"))
        dependency_changed = any(file_digest(Path(p)) != value for p, value in self.db.execute("SELECT path, fingerprint FROM dependencies"))
        self.rebuild = self.full or stored.get("environment") != self.environment or dependency_changed
        if self.rebuild:
            if stored:
                astroid.MANAGER.clear_cache()
            for statement in (
                "DELETE FROM files",
                "DELETE FROM symbols",
                "DELETE FROM rule_results",
                "DELETE FROM reports",
                "DELETE FROM imports",
                "DELETE FROM facts",
            ):
                self.db.execute(statement)
        self.dependency_inputs = {p: file_digest(Path(p)) for p, _ in self.db.execute("SELECT path, fingerprint FROM dependencies")}
        previous = {p: (fingerprint, json.loads(facts)) for p, fingerprint, facts in self.db.execute("SELECT path, fingerprint, facts FROM files")}
        self.fingerprints = scan(self.root)
        self.changed = {p for p, value in self.fingerprints.items() if p not in previous or previous[p][0] != value}
        self.deleted = previous.keys() - self.fingerprints.keys()
        self.files = {}
        for path, fingerprint in self.fingerprints.items():
            facts = extract(self.root, path) if self.rebuild or path in self.changed else previous[path][1]
            self.files[path] = facts
            if self.rebuild or path in self.changed:
                self.db.execute("INSERT OR REPLACE INTO files VALUES (?, ?, ?)", (path, fingerprint, encoded(facts)))
                self.db.execute("DELETE FROM symbols WHERE path=?", (path,))
                self.db.executemany("INSERT OR REPLACE INTO symbols VALUES (?, ?, ?)", [(s["name"], path, encoded(s)) for s in facts["symbols"]])
        for path in self.deleted:
            self.db.execute("DELETE FROM files WHERE path=?", (path,))
            self.db.execute("DELETE FROM symbols WHERE path=?", (path,))
            self.db.execute("DELETE FROM rule_results WHERE owner=?", (path,))
        self.imports_changed = (
            self.rebuild or bool(self.deleted) or any(p not in previous or f["imports"] != previous[p][1]["imports"] for p, f in self.files.items())
        )
        if self.rebuild or self.changed or self.deleted:
            self.db.execute("DELETE FROM reports")
        self.families = {
            "repository": digest(self.fingerprints),
            "imports": digest({p: f["imports"] for p, f in self.files.items()}),
            "symbols": digest({p: f["semantic"] for p, f in self.files.items()}),
            "execution": digest(self.fingerprints),
            "contracts": digest(contracts.SECURITY_CONTRACTS),
            "complexity": digest({p: (f["complexity"], f["tokens"]) for p, f in self.files.items()}),
        }

    def fingerprint(self, rule, owner: str) -> str:
        inputs = [self.fingerprints.get(owner)] if owner else []
        inputs += [self.families[name] for name in rule.inputs if name != "source"]
        return digest((self.environment, rule.id, owner, inputs))

    def reports(self, rule, owner: str):
        row = self.db.execute("SELECT fingerprint, reports FROM rule_results WHERE rule=? AND owner=?", (rule.id, owner)).fetchone()
        if row is None or row[0] != self.fingerprint(rule, owner):
            return None
        try:
            restored = []
            for index, data in json.loads(row[1]):
                if not 0 <= index < len(rule.checks):
                    return None
                data["evidence"] = tuple(data["evidence"])
                restored.append((index, Diagnostic(**data)))
            return restored
        except ValueError, TypeError, KeyError:
            return None

    def save_reports(self, rule, owner: str, reports):
        value = [(rule.checks.index(check), asdict(finding)) for check, finding in reports]
        self.db.execute("INSERT OR REPLACE INTO rule_results VALUES (?, ?, ?, ?)", (rule.id, owner, self.fingerprint(rule, owner), encoded(value)))

    def import_graph(self):
        if self.imports_changed:
            return None
        row = self.db.execute("SELECT value FROM facts WHERE kind='import_modules'").fetchone()
        if row is None:
            return None
        graph = grimp.ImportGraph()
        for module in json.loads(row[0]):
            graph.add_module(module["name"], is_squashed=module["squashed"])
        for source, target, line, detail in self.db.execute("SELECT source, target, line, detail FROM imports"):
            graph.add_import(importer=source, imported=target, line_number=line, line_contents=detail)
        return graph

    def cached_report(self, selected):
        row = self.db.execute("SELECT value FROM reports WHERE selection=?", (encoded(selected),)).fetchone()
        if row:
            try:
                value = json.loads(row[0])
                if isinstance(value, list) and len(value) == 2 and isinstance(value[0], dict) and isinstance(value[1], int):
                    return value
            except ValueError:
                pass
        return None

    def verify_inputs(self):
        if (
            scan(self.root) != self.fingerprints
            or environment(self.root) != self.environment
            or any(file_digest(Path(p)) != value for p, value in self.dependency_inputs.items())
        ):
            raise ValueError("Repository inputs changed during analysis; rerun FlowCheck")

    def publish(self, project, selected, report, code):
        self.verify_inputs()
        self.db.execute("DELETE FROM imports")
        modules = [{"name": name, "squashed": project.graph.is_module_squashed(name)} for name in sorted(project.graph.modules)]
        self.db.execute("INSERT OR REPLACE INTO facts VALUES ('import_modules', ?)", (encoded(modules),))
        for source in sorted(project.graph.modules):
            for target in sorted(project.graph.find_modules_directly_imported_by(source)):
                details = project.graph.get_import_details(importer=source, imported=target)
                for detail in details or [{"line_number": 0, "line_contents": ""}]:
                    self.db.execute("INSERT INTO imports VALUES (?, ?, ?, ?)", (source, target, detail["line_number"], detail["line_contents"]))
        execution = project.execution().to_dict()
        self.db.execute("DELETE FROM relationships")
        for edge in execution["edges"]:
            module = project.module_of[edge["source"]["path"]]
            symbol = edge["source"]["symbol"]
            caller = module if symbol == module else f"{module}.{symbol}"
            self.db.execute(
                "INSERT INTO relationships VALUES (?, ?, ?, ?, ?, ?)",
                (edge["kind"], caller, edge["target"], edge["source"]["path"], edge["source"]["line"], encoded(edge)),
            )
        for kind, value in (("execution", execution), ("metrics", report["metrics"]), ("contracts", contracts.SECURITY_CONTRACTS)):
            self.db.execute("INSERT OR REPLACE INTO facts VALUES (?, ?)", (kind, encoded(value)))
        paths = {
            Path(m.file)
            for name, m in astroid.MANAGER.astroid_cache.items()
            if name != "app" and not name.startswith("app.") and m.file and m.file.endswith((".py", ".pyi"))
        }
        if "hierarchy" in project.__dict__:
            paths |= project.hierarchy.dependency_files
        paths |= project.types.dependency_files
        if not self.rebuild:
            # Cached rule results may still rely on a dependency which no
            # freshly evaluated check needed to read in this revision.
            paths |= {Path(path) for path in self.dependency_inputs}
        self.db.execute("DELETE FROM dependencies")
        for path in paths:
            self.db.execute("INSERT OR REPLACE INTO dependencies VALUES (?, ?)", (str(path), file_digest(path)))
        self.db.execute("INSERT OR REPLACE INTO reports VALUES (?, ?)", (encoded(selected), encoded([report, code])))
        self.db.execute("INSERT OR REPLACE INTO metadata VALUES ('environment', ?)", (self.environment,))
        self.published = True

    def statistics(self) -> dict:
        return {
            "path": str(self.path),
            "rebuilt": self.rebuild,
            "tracked_files": len(self.files),
            "changed_files": len(self.changed),
            "deleted_files": len(self.deleted),
            "rules_evaluated": self.evaluated,
            "units_evaluated": self.units_evaluated,
            "results_reused": self.reused,
        }
