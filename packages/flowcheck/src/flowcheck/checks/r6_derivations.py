"""R6: the same value derived more than once, found through value provenance."""

from astroid import nodes

from flowcheck.failures import Pipeline
from flowcheck.flows import CONTROL, DATA, RETURN
from flowcheck.registry import hit, rule
from flowcheck.sites import FunctionSite, ProjectSite

FAILURE_RECLASSIFIED = rule(
    "FF-R6-002",
    root_cause="R6",
    severity="warning",
    detection="Two callbacks Litestar runs for the same raised exception (exception handler, problem-details map, exception logging hook) each pass the exception to the same app function",
    message="This failure is classified again: another callback for the same exception already derives this.",
    suggestion="Classify the exception once, in one place that both renders and logs it (a single exception handler), instead of re-deriving it in each callback.",
)

DERIVED_TWICE = rule(
    "FF-R6-003",
    root_cause="R6",
    severity="warning",
    detection="A function calls the same side-effect-free app function twice with arguments built from the same values, on paths that both run",
    message="This value was already computed earlier in the function from the same inputs.",
    suggestion="Reuse the earlier result.",
)


def pipeline(ctx) -> Pipeline:
    return ctx.memo("failure-pipeline", lambda: Pipeline(ctx.project, ctx.graph.flows))


@FAILURE_RECLASSIFIED.check(ProjectSite)
def failure_reclassified(_site, ctx):
    flows = ctx.graph.flows
    for callee, uses in pipeline(ctx).repeated():
        first_participant, first = uses[0]
        for participant, point in uses[1:]:
            if participant.function == first_participant.function:
                continue
            yield hit(
                flows.nodes[point],
                f"{participant.function} runs as the {participant.mechanism} "
                f"(registered at {participant.registration.path}:{participant.registration.line})",
                f"{first_participant.function} runs as the {first_participant.mechanism} for the "
                f"same exception and already calls {callee} at {first.path}:{first.line}",
                symbol=participant.function,
            )


def inputs(flows, point) -> frozenset:
    return frozenset(
        source
        for source, _, edge in flows.graph.in_edges(point, data=True)
        if edge["kind"] == DATA
    )


def exclusive(a, b) -> bool:
    """Whether two nodes sit in different branches of one if, match or try."""
    ancestors = {id(node): node for node in a.node_ancestors()}
    common = next((node for node in b.node_ancestors() if id(node) in ancestors), None)
    if common is None:
        return False

    def branch(node):
        child = node
        while child.parent is not common:
            child = child.parent
        for index, block in enumerate(blocks(common)):
            if child in block:
                return index
        return None

    found = branch(a), branch(b)
    if None not in found and found[0] != found[1]:
        return True
    # a ran in a branch that always returns or raises, and b comes after it.
    for ancestor in a.node_ancestors():
        if ancestor is common:
            break
        for block in blocks(ancestor):
            inside = any(a is item or item in a.node_ancestors() for item in block)
            if (
                inside
                and block
                and stops(block[-1])
                and not any(b is item or item in b.node_ancestors() for item in block)
            ):
                return True
    return False


def stops(statement) -> bool:
    return isinstance(
        statement, (nodes.Return, nodes.Raise, nodes.Continue, nodes.Break)
    )


def blocks(node) -> list[list]:
    if isinstance(node, nodes.If):
        return [node.body, node.orelse]
    if isinstance(node, nodes.Match):
        return [[case] for case in node.cases]
    if isinstance(node, (nodes.Try, nodes.TryStar)):
        return [node.body + node.orelse, *([handler] for handler in node.handlers)]
    if isinstance(node, nodes.IfExp):
        return [[node.body], [node.orelse]]
    return []


@DERIVED_TWICE.check(FunctionSite)
def derived_twice(site, ctx):
    flows = ctx.graph.flows
    seen: dict[tuple, nodes.NodeNG] = {}
    for call in flows.within(site.name, "call"):
        if not flows.runs_app_function(call) or not ctx.effects.is_pure(call.name):
            continue
        arguments = flows.arguments(call)
        if not arguments:
            continue
        direct = frozenset(
            source
            for source, _, edge in flows.graph.in_edges(call, data=True)
            if edge["kind"] not in {CONTROL, RETURN}
        )
        key = (
            call.name,
            tuple((argument.name, inputs(flows, argument)) for argument in arguments),
            direct,
        )
        node = flows.nodes[call]
        earlier = seen.get(key)
        if earlier is None:
            seen[key] = node
            continue
        if exclusive(earlier, node):
            continue
        yield hit(
            node,
            f"{call.name} has no side effects",
            f"The same call with the same inputs ran at line {earlier.lineno}",
        )
