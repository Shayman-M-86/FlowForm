"""Subjects the engine visits and checks subscribe to.

A check declares the subject it consumes (``@RULE.check(CallSite)``). Besides
these syntactic subjects, a check may subscribe to a semantic ``EventKind``;
it then receives every event of that kind recorded at one source line for one
target -- one event per modeled invocation -- as a list.
"""

from dataclasses import dataclass

from astroid import nodes

from flowcheck.semantic.model import Entry
from flowcheck.syntax import parameters, path_slots


@dataclass(frozen=True)
class ProjectSite:
    """The whole project, once per analysis, for rules about its overall shape."""

    project: object


@dataclass(frozen=True)
class ModuleSite:
    """One source file of the application, for rules about a whole file."""

    module: str
    path: str  # repository-relative, e.g. app/features/surveys/routes.py
    node: nodes.Module


@dataclass(frozen=True)
class ImportSite:
    """One import statement, resolved through the module dependency graph."""

    module: str
    imported: str
    node: nodes.Import | nodes.ImportFrom


@dataclass(frozen=True)
class FunctionSite:
    name: str  # qualified name
    node: nodes.FunctionDef | nodes.AsyncFunctionDef
    module: str


@dataclass(frozen=True)
class CallSite:
    """A call made directly by a function (not by nested scopes)."""

    node: nodes.Call
    function: FunctionSite
    target: str  # resolved callee symbol, '' when unresolved

    @property
    def module(self) -> str:
        return self.function.module


@dataclass(frozen=True)
class Param:
    argument: nodes.AssignName
    annotation: nodes.NodeNG | None

    @property
    def name(self) -> str:
        return self.argument.name


@dataclass(frozen=True)
class Handler:
    """A route handler actually mounted by the application, with its full path."""

    entry: Entry
    function: nodes.FunctionDef | nodes.AsyncFunctionDef

    @property
    def path(self) -> str:
        return self.entry.path

    @property
    def slots(self) -> dict[str, str]:
        return path_slots(self.entry.path)

    @property
    def params(self) -> tuple[Param, ...]:
        return tuple(Param(arg, hint) for arg, hint in parameters(self.function))


def import_sites(project):
    for module in sorted(project.modules):
        imports = list(
            project.modules[module].nodes_of_class((nodes.Import, nodes.ImportFrom))
        )
        for imported in sorted(project.graph.find_modules_directly_imported_by(module)):
            for detail in project.graph.get_import_details(
                importer=module, imported=imported
            ):
                node = next(
                    (item for item in imports if item.lineno == detail["line_number"]),
                    None,
                )
                if node:
                    yield ImportSite(module, imported, node)
