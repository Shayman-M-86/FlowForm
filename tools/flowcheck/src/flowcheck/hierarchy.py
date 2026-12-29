"""Cheap negative inheritance proofs, with full inference left to Astroid.

Only ordinary class declarations and unambiguous imports/aliases are followed.
Dependencies are located without importing them and parsed with Python's AST,
without Astroid's dependency-wide inference transforms. Unknown bases, dynamic
class factories and ambiguous bindings return None, requiring the original
inference path. All metadata belongs to the current project snapshot.
"""

import ast
import builtins
import importlib.util
from dataclasses import dataclass
from importlib.machinery import PathFinder
from pathlib import Path
from typing import Generic, Protocol

from astroid import nodes


@dataclass(frozen=True)
class Class:
    name: str
    bases: tuple[str, ...]
    members: frozenset[str]


class Hierarchy:
    def __init__(self, project):
        self.project = project
        self._modules: dict[str, tuple[dict[str, list], bool] | None] = {}
        self._classes: dict[str, Class | None] = {}
        self._negative: dict[str, bool | None] = {}
        self.dependency_files: set[Path] = set()

    def non_exception(self, name: str, seen: frozenset[str] = frozenset()) -> bool | None:
        if name in seen:
            return None
        if name not in self._negative:
            cls = self.info(name)
            if cls is None:
                return None
            if cls.name == "builtins.BaseException":
                return False
            bases = [self.non_exception(base, seen | {name}) for base in cls.bases]
            self._negative[name] = False if False in bases else None if None in bases else True
        return self._negative[name]

    def may_override(self, name: str, member: str, seen: frozenset[str] = frozenset()) -> bool | None:
        if name in seen:
            return None
        cls = self.info(name)
        if cls is None:
            return None
        found = []
        for base in cls.bases:
            parent = self.info(base)
            if parent is None:
                found.append(None)
                continue
            if parent.name not in self.project.classes and member in parent.members:
                return True
            found.append(self.may_override(base, member, seen | {name}))
        return True if True in found else None if None in found else False

    def info(self, name: str, seen: frozenset[str] = frozenset()) -> Class | None:
        if name in seen:
            return None
        if name in self._classes:
            return self._classes[name]
        self._classes[name] = None  # recursive aliases and generic bases require inference
        found = self._info(name, seen | {name})
        self._classes[name] = found
        return found

    def _info(self, name: str, seen: frozenset[str]) -> Class | None:
        if name.startswith("builtins."):
            value = getattr(builtins, name.removeprefix("builtins."), None)
            if isinstance(value, type):
                return Class(name, tuple(f"builtins.{base.__name__}" for base in value.__bases__), frozenset(vars(value)))
            return None
        # These stdlib typing roots have no exception ancestry or generated
        # non-dunder methods; their implementation may live in a C extension.
        if name in {"typing.Generic", "typing.Protocol"}:
            return Class(name, ("builtins.object",), frozenset(vars(Generic if name == "typing.Generic" else Protocol)))
        local = self.project.classes.get(name)
        if local is not None:
            bases = tuple(self.project.resolve(base.value if isinstance(base, nodes.Subscript) else base) for base in local.bases)
            if not all(bases) or any(
                isinstance(base, nodes.Subscript) and self.generic_base(target) is not True for base, target in zip(local.bases, bases, strict=False)
            ):
                return None
            return Class(name, bases or ("builtins.object",), frozenset(local.locals))
        module, _, short = name.rpartition(".")
        loaded = self.module(module)
        if loaded is None:
            return None
        bindings, _ = loaded
        definitions = bindings.get(short, [])
        if len(definitions) != 1:
            return None
        definition = definitions[0]
        if not isinstance(definition, ast.ClassDef):
            target = self.reference(module, short, frozenset())
            return self.info(target, seen) if target and target != name else None
        # Decorators can replace classes or generate members. Only the stdlib
        # typing declaration marker is known to leave this metadata intact.
        if any(
            self.expression(module, decorator.func if isinstance(decorator, ast.Call) else decorator, frozenset())
            not in {"typing.dataclass_transform", "typing_extensions.dataclass_transform"}
            for decorator in definition.decorator_list
        ):
            return None
        bases = tuple(self.expression(module, base, frozenset()) for base in definition.bases)
        if not all(bases):
            return None
        members = self.bindings(definition.body)
        if any(isinstance(item, ast.Expr) and isinstance(item.value, ast.Call) for item in definition.body):
            return None  # class-body calls may populate the namespace dynamically
        return Class(name, bases or ("builtins.object",), frozenset(members))

    def module(self, name: str) -> tuple[dict[str, list], bool] | None:
        if name not in self._modules:
            self._modules[name] = None
            if name in self.project.modules:
                source = self.project.sources[name]
                package = self.project.modules[name].package
            else:
                search = None
                spec = None
                try:
                    for index in range(1, len(name.split(".")) + 1):
                        spec = PathFinder.find_spec(".".join(name.split(".")[:index]), search)
                        if spec is None:
                            return None
                        search = spec.submodule_search_locations
                        if index < len(name.split(".")) and search is None:
                            return None
                    if spec is None or not spec.origin or not spec.origin.endswith((".py", ".pyi")):
                        return None
                    path = Path(spec.origin)
                    source = path.read_text(encoding="utf-8-sig")
                    self.dependency_files.add(path)
                    package = spec.submodule_search_locations is not None
                except OSError, ImportError, ValueError:
                    return None
            try:
                tree = ast.parse(source)
            except SyntaxError, ValueError:
                return None
            self._modules[name] = self.bindings(tree.body), package
        return self._modules[name]

    @staticmethod
    def bindings(body) -> dict[str, list]:
        found: dict[str, list] = {}
        for statement in body:
            names = []
            if isinstance(statement, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                names = [statement.name]
            elif isinstance(statement, (ast.Import, ast.ImportFrom)):
                names = [alias.asname or (alias.name.split(".")[0] if isinstance(statement, ast.Import) else alias.name) for alias in statement.names]
            elif isinstance(statement, (ast.Assign, ast.AnnAssign)):
                targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
                names = [node.id for target in targets for node in ast.walk(target) if isinstance(node, ast.Name)]
            else:
                for field in ("body", "orelse", "finalbody", "handlers", "cases"):
                    for name, definitions in Hierarchy.bindings(getattr(statement, field, [])).items():
                        found.setdefault(name, []).extend(definitions)
            for name in names:
                found.setdefault(name, []).append(statement)
        return found

    def reference(self, module: str, name: str, seen: frozenset[tuple[str, str]]) -> str:
        key = module, name
        if key in seen:
            return ""
        loaded = self.module(module)
        if loaded is None:
            return ""
        bindings, package = loaded
        definitions = bindings.get(name, [])
        if not definitions:
            if "*" in bindings:
                return ""
            return f"builtins.{name}" if isinstance(getattr(builtins, name, None), type) else ""
        if len(definitions) != 1:
            return ""
        definition = definitions[0]
        if isinstance(definition, ast.ClassDef):
            return f"{module}.{name}"
        if isinstance(definition, (ast.Assign, ast.AnnAssign)):
            return self.expression(module, definition.value, seen | {key})
        if isinstance(definition, ast.Import):
            return next(
                alias.name if alias.asname else alias.name.split(".")[0]
                for alias in definition.names
                if (alias.asname or alias.name.split(".")[0]) == name
            )
        if isinstance(definition, ast.ImportFrom):
            target = definition.module or ""
            if definition.level:
                try:
                    target = importlib.util.resolve_name("." * definition.level + target, module if package else module.rpartition(".")[0])
                except ImportError, ValueError:
                    return ""
            imported = next(alias.name for alias in definition.names if (alias.asname or alias.name) == name)
            return f"{target}.{imported}"
        return ""

    def expression(self, module: str, node, seen: frozenset[tuple[str, str]]) -> str:
        if isinstance(node, ast.Name):
            return self.reference(module, node.id, seen)
        if isinstance(node, ast.Attribute):
            base = self.expression(module, node.value, seen)
            return f"{base}.{node.attr}" if base else ""
        if isinstance(node, ast.Subscript):
            target = self.expression(module, node.value, seen)
            return target if target and self.generic_base(target) is True else ""
        return ""

    def generic_base(self, name: str, seen: frozenset[str] = frozenset()) -> bool | None:
        """Type arguments erase only for an inherited, unmodified Generic hook."""
        if name in seen:
            return None
        if name in {"typing.Generic", "typing.Protocol"}:
            return True
        cls = self.info(name)
        if cls is None or "__class_getitem__" in cls.members:
            return None
        bases = [self.generic_base(base, seen | {name}) for base in cls.bases]
        return None if None in bases else any(bases)
