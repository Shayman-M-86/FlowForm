"""R8: unnecessary application functionality."""

from astroid import nodes

from flowcheck.registry import hit, rule
from flowcheck.sites import FunctionSite
from flowcheck.syntax import FUNCTION

UNREACHABLE = rule(
    "FF-R8-001",
    root_cause="R8",
    severity="warning",
    detection="A function no entry point (mounted route, guard, middleware, lifespan, app factory or tool entry module) can reach",
    message="No entry point can reach this function.",
    suggestion="Remove it, or connect it to the code that should use it. If a tool or framework runs it, declare that in architecture.py (ENTRY_MODULES) or with a justified suppression.",
)


@UNREACHABLE.check(FunctionSite)
def unreachable(site, ctx):
    graph, function = ctx.graph, site.node
    if site.name in graph.reachable:
        return
    method = isinstance(function.parent, nodes.ClassDef)
    # Methods may be called through dispatch the graph cannot follow.
    if method and function.name in graph.attribute_names:
        return
    # Report the outermost unreachable function only.
    enclosing = function.parent.scope()
    if isinstance(enclosing, FUNCTION) and enclosing.qname() not in graph.reachable:
        return
    callers = (
        sorted(
            caller
            for caller in graph.calls.predecessors(site.name)
            if graph.calls.edges[caller, site.name]["via"] != "module"
        )
        if site.name in graph.calls
        else []
    )
    yield hit(
        function,
        f"Unreachable from {len(graph.roots)} entry points",
        f"Used only by unreachable code: {', '.join(callers)}"
        if callers
        else f"No call or reference to this {'method' if method else 'function'} in app/",
        anchor=f"def {function.name}",
    )
