"""Representational complexity: how a function expresses its behaviour, apart
from how much behaviour it has (dimensions.py). Each rule names one cause."""

from astroid import nodes

from flowcheck import dimensions
from flowcheck.registry import hit, rule
from flowcheck.sites import FunctionSite

KINDS = {
    "IfExp": "conditional expression",
    "Compare": "comparison",
    "BoolOp": "boolean operator",
    "ListComp": "comprehension",
    "SetComp": "comprehension",
    "DictComp": "comprehension",
    "GeneratorExp": "comprehension",
}
CAPTURES = 3  # captured enclosing locals that make an escaping closure worth reporting
ROLES = 3

CAPTURED_CLOSURE = rule(
    "FF-C-008",
    inputs=("source",),
    scope="file",
    root_cause=None,
    severity="warning",
    detection=f"A nested function reads {CAPTURES} or more of its definer's locals without receiving them, and is handed out of its definer (returned, passed or stored) to run later",
    message="This closure depends on values its signature does not show, and runs where they are not visible.",
    suggestion="Make it a top-level function that takes those values as parameters, and bind them where it is handed out (functools.partial): the dependencies become explicit and the function can be read on its own.",
)

EMBEDDED_BEHAVIOUR = rule(
    "FF-C-009",
    inputs=("source",),
    scope="file",
    root_cause=None,
    severity="warning",
    detection="A lambda containing a decision (conditional, comparison, boolean operator or comprehension) passed as an argument to an object being constructed",
    message="Executable policy is embedded inside configuration.",
    suggestion="Give the policy a name: a top-level function, passed by name, that can be read and tested on its own.",
)

MIXED_RESPONSIBILITIES = rule(
    "FF-C-010",
    inputs=("source",),
    scope="file",
    root_cause=None,
    severity="warning",
    detection=f"A function with {ROLES} or more distinct roles: constructing objects, installing process-wide state, defining behaviour that runs later, owning a resource lifecycle",
    message="This function mixes responsibilities that run at different times.",
    suggestion="Keep immediate construction here; move behaviour that runs later (lifecycle, callbacks) into its own top-level functions that receive what they need.",
)


def profile(site, ctx) -> dimensions.Profile:
    return ctx.memo(("dimensions", site.name), lambda: dimensions.profile(site.name, site.node, ctx.shape(site.node)))


@CAPTURED_CLOSURE.check(FunctionSite)
def captured_closure(site, ctx):
    for inner in dimensions.nested_functions(site.node):
        names = dimensions.captured(inner, site.node)
        how = dimensions.escapes(inner, site.node)
        if len(names) < CAPTURES or not how:
            continue
        evidence = [
            f"{inner.name} reads {', '.join(names)} from {site.node.name} without receiving them",
            f"It is {how}, so it runs outside {site.node.name}",
        ]
        releases = [statement for statement in inner.nodes_of_class(nodes.Expr) if dimensions.release_call(statement)]
        if releases:
            evidence.append(f"It owns a resource lifecycle: {len(releases)} cleanup calls")
        if inner.decorators:
            evidence.append(f"Decorated: {', '.join(item.as_string() for item in inner.decorators.nodes)}")
        yield hit(inner, *evidence, anchor=f"closure {inner.name}")


@EMBEDDED_BEHAVIOUR.check(FunctionSite)
def embedded_behaviour(site, ctx):
    for node in dimensions.own(site.node, nodes.Lambda):
        call = node.parent.parent if isinstance(node.parent, nodes.Keyword) else node.parent
        if not isinstance(call, nodes.Call) or not dimensions.is_construction(call):
            continue
        logic = [item for item in node.body.nodes_of_class(dimensions.LOGIC)]
        if not logic and not isinstance(node.body, dimensions.LOGIC):
            continue
        kind = KINDS.get(type(logic[0] if logic else node.body).__name__, "decision")
        keyword = f"{node.parent.arg}=" if isinstance(node.parent, nodes.Keyword) else "an argument"
        yield hit(
            node,
            f"A lambda containing a {kind} is passed as {keyword} to {call.func.as_string()}(...)",
            f"It sits {dimensions.composite_depth(node.statement()) - 1} expressions deep in {site.node.name}",
        )


@MIXED_RESPONSIBILITIES.check(FunctionSite)
def mixed_responsibilities(site, ctx):
    found = profile(site, ctx)
    if found.values["roles"] < ROLES:
        return
    evidence = [f"Roles: {', '.join(found.detail['roles'])}"]
    if found.detail.get("global_writes"):
        evidence.append(f"Process-wide state: {', '.join(found.detail['global_writes'])}")
    if found.detail.get("escaping"):
        evidence.append(f"Runs later: {', '.join(found.detail['escaping'])}")
    yield hit(site.node, *evidence, anchor=f"roles {', '.join(found.detail['roles'])}")
