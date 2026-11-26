"""R1: unnecessary abstraction layers."""

from astroid import nodes

from flowcheck import architecture as a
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
    if (
        len(forwarded) == len(parameters)
        and len(names) == len(forwarded)
        and set(names) == parameters
    ):
        return call
    return None


def forwarders(ctx) -> dict[str, nodes.Call | None]:
    return ctx.memo(
        "forwarders",
        lambda: {
            name: forwarded_call(function)
            for name, function in ctx.project.functions.items()
        },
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
