"""R8: unnecessary application functionality."""

from astroid import nodes

from flowcheck.checks.r6_derivations import pipeline
from flowcheck.effects import result_discarded
from flowcheck.flows import CONTROL
from flowcheck.registry import hit, rule
from flowcheck.sites import CallSite, FunctionSite, ProjectSite
from flowcheck.syntax import FUNCTION

UNREACHABLE = rule(
    "FF-R8-001",
    root_cause="R8",
    severity="warning",
    detection="A function no entry point (mounted route, guard, middleware, lifespan, app factory or tool entry module) can reach",
    message="No entry point can reach this function.",
    suggestion="Remove it, or connect it to the code that should use it. If a tool or framework runs it, declare that in architecture.py (ENTRY_MODULES) or with a justified suppression.",
)

NO_EFFECT_CALL = rule(
    "FF-R8-002",
    root_cause="R8",
    severity="warning",
    detection="A call whose result is discarded, to a function with no side effects, so the call does nothing",
    message="This call does nothing: its result is discarded and the function has no side effects.",
    suggestion="Use the result, or remove the call. If the function was meant to do something, its body does not.",
)


@NO_EFFECT_CALL.check(CallSite)
def no_effect_call(call, ctx):
    if call.target and result_discarded(call.node) and ctx.effects.is_pure(call.target):
        yield hit(
            call.node,
            f"{call.target} only computes and returns a value",
            "The returned value is discarded",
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


FAILURE_REDISPATCHED = rule(
    "FF-R8-003",
    root_cause="R8",
    severity="warning",
    detection="A callback Litestar runs for a raised exception tests the exception against a type Litestar already dispatches on (a registered handler or problem-details key, or HTTPException)",
    message="This callback re-decides which kind of failure this is, which Litestar already dispatched.",
    suggestion="Let the dispatch decide: register a handler per category, or handle failures in one handler, instead of branching on the exception's type again.",
)

OVERWRITTEN = rule(
    "FF-R8-004",
    root_cause="R8",
    severity="warning",
    detection="A value assigned to a local that is read elsewhere in the function, but never read before it is replaced or the function ends",
    message="This value is never read: it is replaced or the function ends first.",
    suggestion="Remove the assignment, or use the value where it was meant to be used.",
)

CONSTANT_CONDITION = rule(
    "FF-R8-005",
    root_cause="R8",
    severity="warning",
    detection="An `if` in a function whose condition is built only from literals, so it always takes the same branch",
    message="This condition never changes: it is built only from literals.",
    suggestion="Remove the condition and keep the branch that runs.",
)


@FAILURE_REDISPATCHED.check(ProjectSite)
def failure_redispatched(_site, ctx):
    flows = ctx.graph.flows
    failures = pipeline(ctx)
    for participant in failures.participants:
        for guard, symbol in failures.redecisions(participant):
            yield hit(
                flows.nodes[guard],
                f"{participant.function} runs as the {participant.mechanism} for a raised exception",
                f"`{guard.name}` tests the exception against {symbol}, which Litestar already dispatches on",
                symbol=participant.function,
            )


@OVERWRITTEN.check(FunctionSite)
def overwritten(site, ctx):
    flows = ctx.graph.flows
    function = site.node
    if any(
        isinstance(node, (nodes.Global, nodes.Nonlocal))
        for node in function.nodes_of_class((nodes.Global, nodes.Nonlocal))
    ) or any(
        isinstance(call.func, nodes.Name) and call.func.name in {"locals", "vars"}
        for call in function.nodes_of_class(nodes.Call)
    ):
        return
    read = {name.name for name in function.nodes_of_class(nodes.Name)}
    for point in flows.within(site.name, "definition"):
        node = flows.nodes.get(point)
        if (
            not isinstance(node, nodes.AssignName)
            or not isinstance(
                node.parent, (nodes.Assign, nodes.AnnAssign, nodes.AugAssign)
            )
            or point.name.startswith("_")
            or point.name not in read
            or flows.graph.out_degree(point)
        ):
            continue
        yield hit(
            node,
            f"{point.name} assigned at line {point.line} reaches no read",
            f"{point.name} is read elsewhere in {site.name}, from other assignments",
        )


@CONSTANT_CONDITION.check(FunctionSite)
def constant_condition(site, ctx):
    flows = ctx.graph.flows
    for guard in flows.within(site.name, "guard"):
        test = flows.nodes.get(guard)
        if not (isinstance(test.parent, nodes.If) and test.parent.test is test):
            continue
        if any(
            edge["kind"] != CONTROL
            for *_, edge in flows.graph.in_edges(guard, data=True)
        ):
            continue
        if any(test.nodes_of_class(nodes.Name)):
            continue  # a builtin or unresolved name: not provably literal
        yield hit(test, f"`{guard.name}` uses no variable, parameter or call")
