"""R6: the same value derived more than once, found through value provenance."""

from astroid import nodes

from flowcheck import similarity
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

DUPLICATED_LOGIC = rule(
    "FF-R6-004",
    root_cause="R6",
    severity="warning",
    detection=f"Two functions, or the derivations of a result inside them, have the same value-provenance graph up to local names (Weisfeiler-Lehman hash; at least {similarity.FUNCTION} points for a function, {similarity.SLICE} for a slice)",
    message="This logic is already implemented elsewhere: the same calls, fields and decisions combine the same way, only the names differ.",
    suggestion="Keep one implementation and call it from both places, or make the difference between them explicit.",
)


def pipeline(ctx) -> Pipeline:
    return ctx.pipeline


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
    return frozenset(source for source, _, edge in flows.graph.in_edges(point, data=True) if edge["kind"] == DATA)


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
            if inside and block and stops(block[-1]) and not any(b is item or item in b.node_ancestors() for item in block):
                return True
    return False


def stops(statement) -> bool:
    return isinstance(statement, (nodes.Return, nodes.Raise, nodes.Continue, nodes.Break))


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
        direct = frozenset(source for source, _, edge in flows.graph.in_edges(call, data=True) if edge["kind"] not in {CONTROL, RETURN})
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


@DUPLICATED_LOGIC.check(ProjectSite)
def duplicated_logic(_site, ctx):
    flows = ctx.graph.flows
    for group in similarity.duplicates(ctx.project, flows):
        first = group[0]
        for item in group[1:]:
            what = "function" if item.granularity == "function" else f"derivation of the {item.anchor.kind} at line {item.anchor.line}"
            node = ctx.project.functions[item.function] if item.granularity == "function" else flows.nodes[item.anchor]
            yield hit(
                node,
                f"The {what} in {item.function} has {item.size} provenance points",
                f"{first.function} ({first.anchor.path}:{first.anchor.line}) has the same graph",
                symbol=item.function,
            )


REPEATED_CONDITION = rule(
    "FF-R6-005",
    root_cause="R6",
    severity="warning",
    detection="A condition tested again where every path to it has already tested the same condition, and nothing on any path in between assigns or mutates what it reads (control-flow graph)",
    message="This condition was already decided on every path that reaches it.",
    suggestion="Use the outcome of the earlier test: on this path its value is already known.",
)

# Calls a re-tested condition may contain without its value changing.
STABLE_CALLS = frozenset({"isinstance", "issubclass", "len", "callable", "hasattr"})


def tested(statement):
    if isinstance(statement, (nodes.If, nodes.While, nodes.Assert)):
        return statement.test
    return None


def stable(test) -> bool:
    for call in test.nodes_of_class(nodes.Call):
        if not (isinstance(call.func, nodes.Name) and call.func.name in STABLE_CALLS):
            return False
    return not any(True for _ in test.nodes_of_class((nodes.Await, nodes.NamedExpr, nodes.Yield)))


def changes(statement, names: set[str], attributes: bool) -> bool:
    for node in statement.nodes_of_class((nodes.AssignName, nodes.DelName)):
        if node.name in names:
            return True
    if isinstance(statement, (nodes.For, nodes.AsyncFor)) and any(t.name in names for t in statement.target.nodes_of_class(nodes.AssignName)):
        return True
    for call in statement.nodes_of_class(nodes.Call):
        receiver = call.func.expr if isinstance(call.func, nodes.Attribute) else None
        if attributes or (isinstance(receiver, nodes.Name) and receiver.name in names):
            return True  # a call may change an attribute the test reads
    return any(isinstance(node, nodes.AssignAttr) for node in statement.nodes_of_class(nodes.AssignAttr)) and attributes


@REPEATED_CONDITION.check(FunctionSite)
def repeated_condition(site, ctx):
    graph = ctx.cfg(site.node)
    seen: dict[str, list] = {}
    for statement in sorted(graph.statements(), key=lambda node: node.lineno or 0):
        test = tested(statement)
        if test is not None and stable(test):
            seen.setdefault(test.as_string(), []).append(statement)
    for text, statements in seen.items():
        for later in statements[1:]:
            earlier = next((first for first in statements if first is not later and graph.dominates(first, later)), None)
            if earlier is None:
                continue
            test = later.test
            names = {node.name for node in test.nodes_of_class(nodes.Name)}
            attributes = any(True for _ in test.nodes_of_class(nodes.Attribute))
            if any(changes(node, names, attributes) for node in graph.between(earlier, later) if not isinstance(node, str)):
                continue
            yield hit(
                test,
                f"`{text}` is tested at line {earlier.lineno}, on every path that reaches line {later.lineno}",
                f"Nothing in between assigns or mutates {', '.join(sorted(names)) or 'what it reads'}",
            )
