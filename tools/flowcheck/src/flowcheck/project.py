"""The shared foundation: Astroid symbols and Grimp import relationships."""

import importlib
import importlib.util
import sys
from contextlib import contextmanager
from functools import cached_property
from pathlib import Path

import astroid
import grimp
from astroid import nodes

from flowcheck import architecture as a
from flowcheck import inference, timing
from flowcheck import vocabulary as v
from flowcheck.facts import Context
from flowcheck.hierarchy import Hierarchy
from flowcheck.semantic.execution import build_execution
from flowcheck.syntax import FUNCTION, parameters
from flowcheck.typeserver import TypeServer


@contextmanager
def source_path(root: Path):
    # Grimp uses find_spec. An app already imported by a caller must not select
    # the live checkout when analysing the baseline. No application code runs.
    previous = sys.modules.pop("app", None)
    sys.path.insert(0, str(root))
    importlib.invalidate_caches()
    try:
        yield
    finally:
        sys.path.pop(0)
        if previous is not None:
            sys.modules["app"] = previous
        importlib.invalidate_caches()


def analysis_root(folder: Path) -> Path:
    """Accept the FlowForm workspace as well as an API-only checkout."""
    folder = folder.resolve()
    if (folder / "tools/flowcheck/pyproject.toml").is_file() and (folder / "backend/app/__init__.py").is_file():
        return folder / "backend"
    return folder


class Project:
    @timing.timed("project.build")
    def __init__(self, root: Path, *, model=None):
        inference.reset()
        self.root = root
        self.repository_model = model
        self.modules: dict[str, nodes.Module] = {}
        self.paths: dict[str, str] = {}
        self.sources: dict[str, str] = {}
        if not (root / "app/__init__.py").is_file():
            raise ValueError(f"{root}: expected FlowForm's app/__init__.py")
        for path in sorted((root / "app").rglob("*.py")):
            if path.is_symlink():
                raise ValueError(f"Refusing symlinked source: {path}")
            relative = path.relative_to(root).as_posix()
            module = relative[:-3].replace("/", ".").removesuffix(".__init__")
            source = path.read_text(encoding="utf-8-sig")
            try:
                tree = astroid.parse(source, module_name=module, path=str(path), apply_transforms=False)
            except astroid.AstroidSyntaxError as exc:
                raise ValueError(f"{relative}: {exc}") from exc
            self.modules[module] = tree
            self.paths[module] = relative
            self.sources[module] = source
        restored = model.import_graph() if model is not None else None
        if restored is not None:
            self.graph = restored
        else:
            with timing.measure("project.import_graph"), source_path(root):
                self.graph = grimp.build_graph("app", include_external_packages=True, cache_dir=None)
        self.module_of = {path: module for module, path in self.paths.items()}
        self.complete_namespace_modules()
        self.functions = {function.qname(): function for tree in self.modules.values() for function in tree.nodes_of_class(FUNCTION)}
        self.classes = {cls.qname(): cls for tree in self.modules.values() for cls in tree.nodes_of_class(nodes.ClassDef)}
        self.calls = {name: tuple(self.own_nodes(function, nodes.Call)) for name, function in self.functions.items()}
        self._ancestors: dict[str, frozenset[str]] = {}
        self._execution = None
        # Inferred types for this snapshot; the server starts on first query.
        self.types = TypeServer(self)

    @cached_property
    def facts(self) -> Context:
        return Context(self)

    @cached_property
    def hierarchy(self) -> Hierarchy:
        return Hierarchy(self)

    @contextmanager
    def activate(self):
        inference.activate(self)
        with source_path(self.root):
            yield

    def close(self) -> None:
        """Stop this project's type server, if one was started."""
        self.types.close()

    def execution(self):
        if self._execution is None:
            with timing.measure("project.execution"):
                self._execution = build_execution(self)
        return self._execution

    @staticmethod
    def own_nodes(function, kind):
        return (node for node in function.nodes_of_class(kind) if node.scope() is function)

    def complete_namespace_modules(self):
        # Grimp skips nested directories without __init__.py (none in the app
        # today; the minimal test specimen's auth0/ is one). Supplement only
        # edges involving these omitted sources using Astroid.
        missing = self.modules.keys() - self.graph.modules
        redirected: dict[str, set[int | None]] = {}
        for module in missing:
            self.graph.add_module(module)
        for module, tree in self.modules.items():
            for node in tree.nodes_of_class((nodes.Import, nodes.ImportFrom)):
                for name, alias in node.names:
                    if isinstance(node, nodes.ImportFrom):
                        target = self.resolve_import(node, alias or name, frozenset())
                    else:
                        target = name
                    while target and target not in self.modules:
                        target = target.rpartition(".")[0]
                    if not target:
                        if module not in missing:
                            continue
                        target = (node.modname or "").split(".")[0] if isinstance(node, nodes.ImportFrom) else name.split(".")[0]
                    if not target or (module not in missing and target not in missing):
                        continue
                    if target not in self.graph.modules:
                        self.graph.add_module(target)
                    self.graph.add_import(
                        importer=module,
                        imported=target,
                        line_number=node.lineno,
                        line_contents=node.as_string(),
                    )
                    if module not in missing:
                        redirected.setdefault(module, set()).add(node.lineno)
        # Grimp, not finding a namespace module, records its import as one of
        # the external package of that name: ``app`` itself. Drop that edge
        # where every line it came from now has its real target.
        for module, lines in redirected.items():
            details = self.graph.get_import_details(importer=module, imported="app")
            if details and all(item["line_number"] in lines for item in details):
                self.graph.remove_import(importer=module, imported="app")

    def resolve(self, expression, seen: frozenset[str] = frozenset()) -> str:
        """Resolve local definitions and import aliases without importing app."""
        if isinstance(expression, nodes.Attribute):
            if isinstance(expression.expr, nodes.Name) and expression.expr.name in {
                "self",
                "cls",
            }:
                frame = expression.scope().parent
                if isinstance(frame, nodes.ClassDef):
                    return f"{frame.qname()}.{expression.attrname}"
            base = self.resolve(expression.expr, seen)
            return f"{base}.{expression.attrname}" if base else ""
        if not isinstance(expression, nodes.Name):
            return ""
        name = expression.name
        _, definitions = expression.lookup(name)
        if len(definitions) != 1:
            return ""
        definition = definitions[0]
        if isinstance(definition, (*FUNCTION, nodes.ClassDef)):
            return definition.qname()
        if isinstance(definition, nodes.Import):
            for imported, alias in definition.names:
                if name == (alias or imported.split(".")[0]):
                    return imported if alias else name
        if isinstance(definition, nodes.ImportFrom):
            return self.resolve_import(definition, name, seen)
        if isinstance(definition, nodes.AssignName) and isinstance(definition.parent, nodes.Assign):
            value = definition.parent.value
            if isinstance(value, (nodes.Name, nodes.Attribute)) and name not in seen:
                return self.resolve(value, seen | {name})
        return ""

    def resolve_import(self, definition, name, seen):
        module = definition.modname or ""
        if definition.level:
            package = definition.root().name
            if not definition.root().package:
                package = package.rpartition(".")[0]
            module = importlib.util.resolve_name("." * definition.level + module, package)
        for imported, alias in definition.names:
            if name != (alias or imported):
                continue
            target = f"{module}.{imported}"
            if module in self.modules and target not in seen:
                exported = self.modules[module].locals.get(imported, [])
                if len(exported) == 1 and isinstance(exported[0], nodes.ImportFrom):
                    return self.resolve_import(exported[0], imported, seen | {target})
            return target
        return ""

    def ancestors(self, qualified: str) -> frozenset[str]:
        """The class and every resolvable base, including external roots."""
        cached = self._ancestors.get(qualified)
        if cached is not None:
            return cached
        self._ancestors[qualified] = frozenset({qualified})  # cycle guard
        cls = self.classes.get(qualified)
        found = {qualified}
        for base in cls.bases if cls else ():
            resolved = self.resolve(base)
            if resolved:
                found |= self.ancestors(resolved)
        self._ancestors[qualified] = frozenset(found)
        return self._ancestors[qualified]

    def is_external(self, qualified: str) -> bool:
        """A resolved name from a library or the standard library, outside the repository."""
        package, dot, _ = qualified.partition(".")
        return bool(dot) and package not in {module.partition(".")[0] for module in self.modules}

    def is_model(self, qualified: str) -> bool:
        return bool(self.ancestors(qualified) & v.MODELS)

    def is_value_type(self, qualified: str) -> bool:
        """Models, errors and enums are data, never startup-owned dependencies."""
        return bool(self.ancestors(qualified) & v.VALUE_TYPES)

    def has_custom_validation(self, qualified: str, seen=frozenset()) -> bool:
        cls = self.classes.get(qualified)
        if cls is None or qualified in seen:
            return False
        if "revalidate_instances" in cls.as_string():
            return True
        for function in cls.mymethods():
            if function.name == "model_validate":
                return True
            if function.decorators:
                for decorator in function.decorators.nodes:
                    target = decorator.func if isinstance(decorator, nodes.Call) else decorator
                    if self.resolve(target) in v.PYDANTIC_VALIDATORS:
                        return True
        return any(self.has_custom_validation(self.resolve(base), seen | {qualified}) for base in cls.bases)

    def is_model_subtype(self, actual: str, expected: str) -> bool:
        return expected in self.ancestors(actual)

    def operation(self, call) -> str | None:
        """'database' or 'external' when a call performs I/O, else None."""
        target = self.resolve(call.func)
        if a.is_repository_symbol(target) and target not in self.classes:
            return "database"
        if a.is_integration(target):
            return "external"
        if isinstance(call.func, nodes.Attribute):
            receiver = call.func.expr
            if isinstance(receiver, nodes.Name):
                function = call.scope()
                if isinstance(function, FUNCTION):
                    for argument, annotation in parameters(function):
                        if argument.name != receiver.name or annotation is None:
                            continue
                        typ = self.resolve(annotation)
                        if typ in v.ASYNC_SESSIONS or typ in v.POSTGRES_CONNECTIONS:
                            return "database"
                        if typ in v.HTTP_CLIENTS:
                            return "external"
            # Aliases, loop variables, attributes and call results: ask the
            # type server what the receiver is.
            inferred = self.types.symbols(receiver)
            if inferred & (v.ASYNC_SESSIONS | v.POSTGRES_CONNECTIONS):
                return "database"
            if inferred & v.HTTP_CLIENTS:
                return "external"
        return None

    def operation_chain(self, name: str, seen: frozenset[str] = frozenset()) -> tuple[str, ...]:
        if name in seen:
            return ()
        for call in self.calls.get(name, ()):
            target = self.resolve(call.func)
            if self.operation(call):
                return name, target or call.func.as_string()
            if target in self.functions:
                chain = self.operation_chain(target, seen | {name})
                if chain:
                    return (name, *chain)
        return ()

    def affected(self, paths: set[str]) -> set[str]:
        """Include dependencies and consumers from the complete import graph."""
        selected = {module for module, path in self.paths.items() if path in paths}
        pending = list(selected)
        while pending:
            module = pending.pop()
            if module not in self.graph.modules:
                continue
            adjacent = self.graph.find_modules_directly_imported_by(module) | self.graph.find_modules_that_directly_import(module)
            for other in adjacent & self.modules.keys() - selected:
                selected.add(other)
                pending.append(other)
        return {self.paths[module] for module in selected}
