"""R2: shared dependency construction and execution-scoped lifetimes."""

from itertools import pairwise

from astroid import nodes

from flowcheck import architecture as a
from flowcheck import behaviour, dimensions
from flowcheck import vocabulary as v
from flowcheck.checks.support import event_hit
from flowcheck.operations import method_name, query_tables
from flowcheck.registry import hit, rule
from flowcheck.semantic.model import EventKind
from flowcheck.sites import CallSite, FunctionSite, ProjectSite
from flowcheck.syntax import FUNCTION, parameters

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


RELEASE_NOT_GUARANTEED = rule(
    "FF-R2-007",
    root_cause="R2",
    severity="warning",
    detection="A resource acquired into a local name (an HTTP client, a session, a connection, an opened file) and released in the same function, where some path out of the function, normal or exceptional, skips every release (control-flow graph)",
    message="This resource is not released on every path: an exception or an early return skips the release.",
    suggestion="Acquire it with `with`/`async with`, or release it in a `finally` block (or on an ExitStack), so every path gives it back.",
)


def acquired_name(operation) -> str:
    """The local name an acquire call's result is assigned to."""
    node = operation.node.parent
    if isinstance(node, nodes.Await):
        node = node.parent
    if isinstance(node, nodes.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], nodes.AssignName):
        return node.targets[0].name
    return ""


def handed_on(function, name: str) -> bool:
    """The resource leaves the function (returned, yielded or stored), so its
    release is someone else's."""
    for node in function.nodes_of_class((nodes.Return, nodes.Yield, nodes.Assign)):
        value = node.value
        if isinstance(node, nodes.Assign) and not any(isinstance(t, (nodes.AssignAttr, nodes.Subscript)) for t in node.targets):
            continue
        if value is not None and any(item.name == name for item in value.nodes_of_class(nodes.Name)):
            return True
    return False


def describe_escape(graph, path) -> str:
    for source, target in pairwise(path):
        kinds = graph.graph.edges[source, target]["kinds"]
        if kinds & {"exception", "raise", "reraise"}:
            return f"If `{graph.label(source)}` raises, the exception leaves the function without a release"
        if "return" in kinds:
            return f"`{graph.label(source)}` returns without a release"
    return f"The path ends at {path[-1]} without a release"


@RELEASE_NOT_GUARANTEED.check(FunctionSite)
def release_not_guaranteed(site, ctx):
    found = ctx.operations.of(site.name)
    graph = None
    for acquire in found:
        if acquire.kind != "acquire" or not isinstance(acquire.node, nodes.Call):
            continue
        name = acquired_name(acquire)
        releases = [item for item in found if item.kind == "release" and item.receiver == name]
        if not name or not releases or handed_on(site.node, name):
            continue
        graph = graph or ctx.cfg(site.node)
        statement = acquire.node.statement()
        stops = [item.node.statement() for item in releases]
        for start in graph.after(statement):
            path = graph.escape(start, stops)
            if path is None:
                continue
            yield hit(
                statement,
                f"{name} is acquired here and released at line{'s' if len(stops) > 1 else ''} {', '.join(str(stop.lineno) for stop in stops)}",
                describe_escape(graph, [statement, *path]),
            )
            break


WRITE_OUTSIDE_TRANSACTION = rule(
    "FF-R2-008",
    root_cause="R2",
    severity="error",
    detection="An endpoint reaches a database write without a surrounding transaction or subsequent commit. Native PostgreSQL writes commit individually outside a transaction; SQLAlchemy session writes may be discarded",
    message="This database write is outside an explicit transaction on this path.",
    suggestion="Wrap the service workflow in `async with conn.transaction():` or `async with session.begin():` so its writes commit together.",
)

TRANSACTION_METHODS = frozenset({"begin", "begin_nested", "transaction"})


def in_transaction(node) -> bool:
    """Inside a ``with ...begin()`` block of its own function."""
    for ancestor in node.node_ancestors():
        if isinstance(ancestor, (*FUNCTION, nodes.ClassDef)):
            return False
        if isinstance(ancestor, (nodes.With, nodes.AsyncWith)):
            for item, _ in ancestor.items:
                if isinstance(item, nodes.Call) and isinstance(item.func, nodes.Attribute) and item.func.attrname in TRANSACTION_METHODS:
                    return True
    return False


def commits_after(function, node) -> bool:
    return any(
        isinstance(call.func, nodes.Attribute) and call.func.attrname == "commit" and (call.lineno or 0) > (node.lineno or 0)
        for call in function.nodes_of_class(nodes.Call)
    )


def calls_to(project, name: str, target: str) -> list:
    """Calls in ``name`` that run ``target``: resolved by name, or a method
    call on an injected service (``projects.create_project(...)``)."""
    short = target.rsplit(".", 1)[-1]
    return [
        call
        for call in project.calls.get(name, ())
        if project.resolve(call.func) == target or (isinstance(call.func, nodes.Attribute) and call.func.attrname == short)
    ]


def autocommits(project) -> bool:
    """A SQLAlchemy plugin configured to commit per request covers every write."""
    return any(
        keyword.arg == "before_send_handler"
        for tree in project.modules.values()
        for call in tree.nodes_of_class(nodes.Call)
        for keyword in call.keywords or []
    )


@WRITE_OUTSIDE_TRANSACTION.check(ProjectSite)
def write_outside_transaction(_site, ctx):
    project = ctx.project
    if autocommits(project):
        return
    operations = ctx.operations
    runs = behaviour.runs(ctx.graph)
    reported: set[int] = set()
    for endpoint in ctx.system.endpoints.values():
        # asyncpg commits a single statement atomically, including data-modifying
        # CTEs. Multiple writes still need one transaction around the workflow.
        writes = [
            item
            for function in ctx.system.reached(endpoint.handler)
            for item in operations.of(function)
            if item.kind == "write" and item.resource == "database" and item.target not in project.functions
        ]
        if len(writes) == 1 and isinstance(call := writes[0].node, nodes.Call) and method_name(call) in v.POSTGRES_QUERIES:
            if query_tables(project, call)[1] and not any(
                isinstance(node, (nodes.For, nodes.AsyncFor, nodes.While, nodes.Comprehension)) for node in call.node_ancestors()
            ):
                continue
        pending: list[tuple[str, bool, tuple[str, ...]]] = [(endpoint.handler, False, (endpoint.handler,))]
        seen: set[tuple[str, bool]] = set()
        while pending:
            name, covered, chain = pending.pop()
            if (name, covered) in seen or name not in project.functions:
                continue
            seen.add((name, covered))
            function = project.functions[name]
            for item in operations.of(name):
                if item.kind != "write" or item.resource != "database" or item.target in project.functions:
                    continue
                if covered or in_transaction(item.node) or commits_after(function, item.node) or id(item.node) in reported:
                    continue
                reported.add(id(item.node))
                yield hit(
                    item.node,
                    f"{endpoint.key}: {' -> '.join(chain)} writes `{item.node.as_string()[:80]}`",
                    "No transaction encloses it here or around any call leading to it, and nothing commits after it",
                )
            for target in runs.successors(name) if name in runs else ():
                sites = calls_to(project, name, target)
                # Covered on the way in when every call leading there is inside
                # a transaction (a framework edge with no call site keeps it).
                inside = covered or (bool(sites) and all(in_transaction(call) for call in sites))
                pending.append((target, inside, (*chain, target)))
