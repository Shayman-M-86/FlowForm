"""R2: shared dependency construction and execution-scoped lifetimes."""

from astroid import nodes

from flowcheck import architecture as a
from flowcheck import dimensions
from flowcheck import vocabulary as v
from flowcheck.checks.support import event_hit
from flowcheck.registry import hit, rule
from flowcheck.semantic.model import EventKind
from flowcheck.sites import CallSite, FunctionSite
from flowcheck.syntax import parameters

EXECUTION_LIFETIMES = {"request", "job"}
RESOURCE_KINDS = {"session", "connection"}

RECONSTRUCTED = rule(
    "FF-R2-001",
    root_cause="R2",
    severity="error",
    detection="Known HTTP/database infrastructure constructors, or application services constructed by core, created inside feature business operations, capabilities, or workers. Models, errors and enums are values and never count",
    message="A startup-owned dependency is reconstructed on a request or job path.",
    suggestion="Construct it at startup and inject the existing instance.",
)
SESSION_ON_SHARED = rule(
    "FF-R2-002",
    root_cause="R2",
    severity="error",
    detection="A core-constructed shared class stores a typed `AsyncSession` method parameter on itself",
    message="A shared instance retains a request-scoped database session.",
    suggestion="Pass the session to the operation that needs it; keep it out of shared instance state.",
)
RETAINED = rule(
    "FF-R2-003",
    root_cause="R2",
    severity="error",
    severity_note="Error for sessions/connections; warning for identity/authorization data",
    detection="An application-owned object retains execution-scoped resources or context through calls, fields or container aliases",
    message="An application-owned object retains an execution-scoped resource.",
    suggestion="Pass the resource to the operation that needs it; keep it out of shared state and provider caches.",
    # The semantic proof covers the structural session-on-self pattern.
    supersedes=("FF-R2-002",),
)
CACHED = rule(
    "FF-R2-004",
    root_cause="R2",
    severity="error",
    detection="A cached provider retains an execution-scoped resource in its returned object graph",
    message="An application-owned object retains an execution-scoped resource.",
    suggestion=RETAINED.suggestion,
)
FORK_RESOURCE = rule(
    "FF-R2-005",
    root_cause="R2",
    severity="error",
    detection="A worker-local `SharedKeyCache` is constructed outside a lifespan",
    message="The worker-local cache handle is constructed outside a worker lifespan.",
    suggestion="Open SharedKeyCache in the worker application lifespan, after fork.",
)

# Structural fallback for code the semantic model does not reach.
CONSTRUCTED_CLIENTS = v.HTTP_CLIENTS | v.ENGINE_FACTORIES


@RECONSTRUCTED.check(CallSite, fallback=True)
def constructed_in_business(call, ctx):
    if not a.is_runtime_business(call.module):
        return
    if call.target not in CONSTRUCTED_CLIENTS and call.target not in (ctx.arch.startup_classes):
        return
    # A helper that only startup or a lifespan actually calls is construction
    # owned by core/, wherever it is defined.
    edges = ctx.call_edges.get((ctx.project.paths[call.module], call.node.lineno or 1))
    if edges and all(edge.lifetime == "application" and edge.phase in {"startup", "lifespan"} for edge in edges):
        return
    yield hit(
        call.node,
        f"Resolved construction: {call.target}",
        "core/ owns shared dependency construction.",
        message="Shared dependency is constructed inside a business operation.",
        suggestion="Construct the dependency at startup and inject the existing instance.",
    )


@RECONSTRUCTED.check(EventKind.CONSTRUCTION)
def reconstructed(events, ctx):
    events = [event for event in events if event.lifetime in EXECUTION_LIFETIMES]
    if events:
        yield event_hit(events[0], events[0].target, events[0].context)


@FORK_RESOURCE.check(EventKind.CONSTRUCTION)
def cache_outside_lifespan(events, ctx):
    events = [event for event in events if event.target == v.SHARED_KEY_CACHE and event.phase != "lifespan" and event.lifetime != "unknown"]
    if events:
        yield event_hit(events[0], events[0].target, events[0].context)


@SESSION_ON_SHARED.check(FunctionSite)
def session_stored_on_self(function, ctx):
    owner = function.name.rpartition(".")[0]
    if owner not in ctx.arch.startup_classes:
        return
    project = ctx.project
    annotations = {argument.name: hint for argument, hint in parameters(function.node)}
    for assignment in project.own_nodes(function.node, nodes.Assign):
        if (
            isinstance(assignment.value, nodes.Name)
            and project.resolve(annotations.get(assignment.value.name)) in v.ASYNC_SESSIONS
            and any(isinstance(target, nodes.AssignAttr) and target.expr.as_string() == "self" for target in assignment.targets)
        ):
            yield hit(assignment, f"{owner} is constructed by core/.", assignment.as_string())


def retention(event):
    resource = any(set(fact.kinds) & RESOURCE_KINDS for fact in event.inputs)
    blocking = resource or event.kind == EventKind.CACHED_REQUEST
    return event_hit(
        event,
        event.detail,
        *event.owner.origins,
        *(origin for fact in event.inputs for origin in fact.origins),
        message=None if resource else "An application-owned object retains request-derived identity or authorization context.",
        suggestion=None
        if blocking
        else "Investigate cross-request use; preserve intentional keyed caching with explicit freshness and scope contracts.",
        severity=None if blocking else "warning",
    )


@RETAINED.check(EventKind.RETENTION)
def retained(events, ctx):
    yield retention(events[0])


@CACHED.check(EventKind.CACHED_REQUEST)
def cached(events, ctx):
    yield retention(events[0])


FRAGILE_CLEANUP = rule(
    "FF-R2-006",
    root_cause="R2",
    severity="warning",
    detection="A `finally` block releases two or more resources in sequence (shutdown, close, uninstrument, dispose, ...): if one release raises, the rest never run",
    message="Cleanup after the first release only runs if every earlier release succeeds.",
    suggestion="Register each release as its resource is acquired, on a contextlib.ExitStack or AsyncExitStack: every callback runs, in reverse order, even when one raises.",
)


@FRAGILE_CLEANUP.check(FunctionSite)
def fragile_cleanup(site, ctx):
    for block in dimensions.own(site.node, nodes.Try):
        cleanup = [statement for statement in block.finalbody if dimensions.release_call(statement)]
        if len(cleanup) < 2:
            continue
        yield hit(
            cleanup[1],
            f"{len(cleanup)} releases in one finally block: {', '.join(statement.as_string() for statement in cleanup)}",
            f"If `{cleanup[0].as_string()}` raises, the {len(cleanup) - 1} after it are skipped",
        )
