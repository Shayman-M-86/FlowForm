"""Project graphs for checks that need paths, reachability or cycles.

Two NetworkX graphs, built once per analysis and shared through ``ctx.graph``:

``calls``
    Functions, classes and modules of ``app/``. An edge means "can make the
    target run": a call or await the semantic model interpreted, a static
    reference (a handler listed in a router, a hook passed as a value), a
    module import, or framework ownership (dunder methods, overrides of
    third-party hooks, registering decorators). Every edge carries ``via``.

``imports``
    Runtime imports between ``app`` modules; ``TYPE_CHECKING`` imports are
    left out because they never execute.

Helpers cover the common questions; any NetworkX algorithm works on the graphs
directly:

    ctx.graph.reachable                      # what some entry point can run
    ctx.graph.path(handler, function)        # shortest call chain, for evidence
    ctx.graph.cycle(ctx.graph.imports, a, b) # an import cycle through a -> b
    networkx.immediate_dominators(ctx.graph.calls, root)

``flows``
    Value provenance (see flows.py): where each value comes from and which
    conditions decide whether code runs, across function calls:

    ctx.graph.flows.origins(ctx.graph.flows.point(call))

Nodes are qualified names, so they match ``project.functions``,
``project.classes`` and the execution model's symbols.
"""

from functools import cached_property

import networkx as nx
from astroid import nodes

from flowcheck import architecture as a
from flowcheck import vocabulary as v
from flowcheck.flows import Flows
from flowcheck.syntax import FUNCTION

# Execution edge kinds that make their target run.
RUNS = frozenset({"call", "await", "binding", "injection"})


class Graphs:
    def __init__(self, project, execution):
        self.project = project
        self.execution = execution

    # Graphs --------------------------------------------------------------------

    @cached_property
    def calls(self) -> nx.DiGraph:
        project = self.project
        graph = nx.DiGraph()
        definitions = {**project.functions, **project.classes}
        for edge in self.execution.edges:
            module = project.module_of.get(edge.source.path)
            if module and edge.kind in RUNS:
                graph.add_edge(f"{module}.{edge.source.symbol}", edge.target, via=edge.kind)
        for tree in project.modules.values():
            for node in tree.nodes_of_class((nodes.Name, nodes.Attribute)):
                target = project.resolve(node)
                if target in definitions:
                    graph.add_edge(owner(node), target, via="reference")
        # Inferred receiver types resolve calls that syntax and context-free
        # execution cannot, including methods on pattern-matched values. These
        # calls must inform reachability as well as behaviour measurements.
        for target, calls in self.flows.callers.items():
            for call in calls:
                if not graph.has_edge(call.symbol, target):
                    graph.add_edge(call.symbol, target, via="call")
        # Running a definition means its module was imported.
        for name, definition in definitions.items():
            graph.add_edge(name, definition.root().name, via="module")
        for importer, imported in self.imports.edges:
            graph.add_edge(importer, imported, via="import")
        for name, function in project.functions.items():
            if reason := self.framework_owned(function):
                graph.add_edge(owner(function), name, via=reason)
        return graph

    @cached_property
    def flows(self) -> Flows:
        return Flows(self.project, self.project.types)

    @cached_property
    def imports(self) -> nx.DiGraph:
        return runtime_imports(self.project)

    @cached_property
    def features(self) -> nx.DiGraph:
        """``imports`` collapsed onto feature packages (``app.features.x``)."""
        graph = nx.DiGraph()
        for importer, imported in self.imports.edges:
            source, target = a.feature_of(importer), a.feature_of(imported)
            if source and target and source != target:
                graph.add_edge(source, target)
        return graph

    # Questions -------------------------------------------------------------------

    @cached_property
    def roots(self) -> frozenset[str]:
        """Where execution starts: modelled entries, the app factory and the
        modules tools run directly."""
        return frozenset(
            {entry.symbol for entry in self.execution.entries}
            | {a.APP_FACTORY}
            | {module for module in a.ENTRY_MODULES if module in self.project.modules}
        )

    @cached_property
    def reachable(self) -> frozenset[str]:
        """Every node some root can make run."""
        found: set[str] = set()
        for root in self.roots:
            if root in self.calls:
                found |= {root} | nx.descendants(self.calls, root)
        return frozenset(found)

    @cached_property
    def attribute_names(self) -> frozenset[str]:
        """Attribute names accessed anywhere: a method with one of these names
        may be called through dynamic dispatch the graph cannot follow."""
        return frozenset(node.attrname for tree in self.project.modules.values() for node in tree.nodes_of_class(nodes.Attribute))

    def path(self, source: str, target: str) -> list[str]:
        """The shortest chain of calls from source to target, or [] if none."""
        try:
            return nx.shortest_path(self.calls, source, target)
        except nx.NetworkXNoPath, nx.NodeNotFound:
            return []

    @staticmethod
    def cycle(graph: nx.DiGraph, source: str, target: str) -> list[str]:
        """A shortest cycle through the edge source -> target, or [] if none."""
        if not graph.has_edge(source, target):
            return []
        try:
            return [source, *nx.shortest_path(graph, target, source)]
        except nx.NetworkXNoPath:
            return []

    def module_cycle(self, module: str) -> frozenset[str]:
        """The modules in a runtime import cycle with ``module`` (empty if none)."""
        component = self.import_components.get(module, frozenset())
        return component if len(component) > 1 else frozenset()

    @cached_property
    def import_components(self) -> dict[str, frozenset[str]]:
        return {module: frozenset(component) for component in nx.strongly_connected_components(self.imports) for module in component}

    def framework_owned(self, function) -> str:
        """Why the framework or Python runs this function without a visible
        call, or "" if nothing does."""
        if function.name.startswith("__") and function.name.endswith("__"):
            return "dunder"
        for decorator in function.decorators.nodes if function.decorators else ():
            target = self.project.resolve(decorator.func if isinstance(decorator, nodes.Call) else decorator)
            if target not in v.TRANSPARENT_DECORATORS:
                return f"decorator {target or decorator.as_string()}"
        cls = function.parent
        if isinstance(cls, nodes.ClassDef):
            if self.project.hierarchy.may_override(cls.qname(), function.name) is False:
                return ""
            try:
                for ancestor in cls.ancestors():
                    external = not a.inside(ancestor.qname(), a.APP)
                    if external and function.name in ancestor.locals:
                        return f"overrides {ancestor.qname()}"
            except Exception:  # astroid inference can fail on exotic bases
                return "overrides an unresolved base"
        return ""


def runtime_imports(project) -> nx.DiGraph:
    """Imports between app modules that execute (``TYPE_CHECKING`` ones don't)."""
    graph = nx.DiGraph()
    graph.add_nodes_from(project.modules)
    for importer, tree in project.modules.items():
        runtime_lines = {node.lineno for node in tree.nodes_of_class((nodes.Import, nodes.ImportFrom)) if not type_checking_only(node)}
        for imported in project.graph.find_modules_directly_imported_by(importer):
            if imported not in project.modules:
                continue
            details = project.graph.get_import_details(importer=importer, imported=imported)
            if any(item["line_number"] in runtime_lines for item in details):
                graph.add_edge(importer, imported)
    return graph


def owner(node) -> str:
    """The function, class or module whose code contains ``node``."""
    scope = node if isinstance(node, (*FUNCTION, nodes.ClassDef)) else node.scope()
    if scope is node:
        scope = node.parent.scope()
    while not isinstance(scope, (*FUNCTION, nodes.ClassDef, nodes.Module)):
        scope = scope.parent.scope()
    return scope.qname()


def type_checking_only(node) -> bool:
    """True for imports inside ``if TYPE_CHECKING:``, which never execute."""
    parent = node.parent
    while parent is not None and not isinstance(parent, nodes.Module):
        if isinstance(parent, nodes.If) and parent.test.as_string() in {
            "TYPE_CHECKING",
            "typing.TYPE_CHECKING",
        }:
            return True
        parent = parent.parent
    return False
