"""R1: unnecessary abstraction layers."""

from astroid import nodes

from flowcheck import architecture as a
from flowcheck.contribution import INLINE_TOKENS, Contribution
from flowcheck.registry import hit, rule
from flowcheck.sites import FunctionSite
from flowcheck.syntax import body_call, call_arguments

FORWARDING_CHAIN = rule(
    "FF-R1-001",
    root_cause="R1",
    severity="warning",
    detection="Three or more unchanged forwarding functions in a resolved call chain; decorated functions and route entry points are excluded",
    message="Multiple unchanged delegation layers may be unnecessary.",
    suggestion="Keep the function that owns the operation and remove forwarding layers without a contract.",
)

LOW_CONTRIBUTION = rule(
    "FF-R1-002",
    root_cause="R1",
    severity="warning",
    # The composition root's build methods are the designed construction seams.
    paths=("app/**", "!app/core/**"),
    detection="A small one-off value wrapper, or a same-module work helper whose reading cost remains at least 0.75 after accounting for executable syntax tokens, meaningful steps and reuse; framework callbacks and forwarding layers are excluded",
    message="This helper adds little relative to the extra call.",
    suggestion="Consider inlining this isolated check or expression into its caller. Retain a separate helper when its substance, reuse or explicit contract justifies it.",
)

# Small syntax expressions can be inlined; a larger configuration can be named.
SMALL = INLINE_TOKENS
ISOLATED_COST = 0.75

EXPLAINED = {
    "constant": "Only returns a constant value",
    "constructor": "Only constructs one object from its parameters and constants",
    "repackage": "Only regroups its parameters",
}


def forwarded_call(function) -> nodes.Call | None:
    """The call a function returns when it forwards all parameters unchanged."""
    if function.decorators or function.name.startswith("__") or len(function.body) != 1:
        return None
    statement = function.body[0]
    if not isinstance(statement, nodes.Return):
        return None
    call = body_call(statement)
    if call is None:
        return None
    parameters = {arg.name for arg in function.args.arguments} - {"self", "cls"}
    forwarded = call_arguments(call)
    names = [arg.name for arg in forwarded if isinstance(arg, nodes.Name)]
    if len(forwarded) == len(parameters) and len(names) == len(forwarded) and set(names) == parameters:
        return call
    return None


def forwarders(ctx) -> dict[str, nodes.Call | None]:
    return ctx.memo(
        "forwarders",
        lambda: {name: forwarded_call(function) for name, function in ctx.project.functions.items()},
    )


@FORWARDING_CHAIN.check(FunctionSite)
def forwarding_chain(function, ctx):
    # A route-to-service delegation and a single repository wrapper are normal.
    if a.is_route_module(function.module):
        return
    wrappers = forwarders(ctx)
    chain, current = [], function.name
    while current not in chain and (wrapper := wrappers.get(current)) is not None:
        chain.append(current)
        current = ctx.project.resolve(wrapper.func)
    if len(chain) >= 3:
        yield hit(function.node, " -> ".join([*chain, current]))


@LOW_CONTRIBUTION.check(FunctionSite)
def low_contribution(site, ctx):
    function = site.node
    found: Contribution = ctx.contributions[site.name]
    # Forwarding is FF-R1-001's concern: one forwarding layer is normal there.
    if found.referenced or len(found.callers) != 1 or found.kind == "forwards":
        return
    if function.decorators or ctx.graph.framework_owned(function):
        return
    if found.kind in EXPLAINED:
        if found.return_tokens > SMALL:
            return
        detail = [EXPLAINED[found.kind], f"Returns {found.return_tokens} syntax tokens; above {SMALL} it would count as configuration"]
    else:
        # A service operation or repository query reached from another module
        # is an architectural boundary. Assess private implementation hops here.
        caller = ctx.project.functions.get(found.callers[0])
        if caller is None or caller.root() is not function.root() or found.delegation_cost < ISOLATED_COST:
            return
        detail = [
            f"Encapsulates {found.body_tokens} syntax tokens and {found.steps} meaningful steps",
            f"Helper reading cost {found.delegation_cost:.2f} (isolated-helper review threshold {ISOLATED_COST})",
        ]
    yield hit(
        function,
        *detail,
        f"Only caller: {found.callers[0]}",
        anchor=f"def {function.name}",
    )
