"""R5: redundant validation and authorization, and missing boundary guarantees."""

from flowcheck import architecture as a
from flowcheck import vocabulary as v
from flowcheck.checks.support import event_hit
from flowcheck.parameters import annotation
from flowcheck.registry import Location, hit, rule
from flowcheck.semantic.model import EventKind
from flowcheck.sites import Handler

REVALIDATION = rule(
    "FF-R5-001",
    root_cause="R5",
    severity="warning",
    detection="The same model guarantee reaches validation through all modeled invocations, including across calls",
    message="The same model guarantee reaches validation through every modeled invocation.",
    suggestion="Reuse the validated model after reviewing the modeled entry paths and any required custom behavior.",
)
PERMISSION_RELOOKUP = rule(
    "FF-R5-002",
    root_cause="R5",
    severity="warning",
    detection="A core permission lookup matches the guarded request's established subject/resource scope",
    message="Permission data is retrieved again for an already authorized request resource.",
    suggestion="Investigate reusing the guard's grant; preserve any explicit requirement for fresher permission data.",
)
MISSING_GUARD = rule(
    "FF-R5-004",
    root_cause="R5",
    severity="error",
    detection="A mounted route declares a permission without an attached guard",
    message="A mounted route declares a permission without a guard to enforce it.",
    suggestion="Attach the permission guard to the route or its mounted router.",
)
UNGUARDED_WRITE = rule(
    "FF-R5-006",
    root_cause="R5",
    severity="warning",
    detection="A mounted route reaches a database write (a repository write, flush or commit) without an authorization guard",
    message="A mounted route writes to the database without an authorization guard.",
    suggestion="Attach the permission guard to the route or its router. If the route is deliberately public (for example, link-token access), suppress this with the reason.",
)
PATH_ANNOTATION = rule(
    "FF-R5-005",
    root_cause="R5",
    severity="error",
    paths=a.patterns("routes"),
    detection="A consumed path parameter lacks an effective Litestar path annotation, uses another source marker, or skips validation",
    message="Path parameter requires an effective Litestar path annotation.",
    suggestion="Use FromPath[T], Annotated[T, PathParameter(...)], or an assignment alias such as PathDatabaseId = Annotated[DatabaseId, PathParameter(gt=0)].",
)


@REVALIDATION.check(EventKind.VALIDATION)
def revalidation(events, ctx):
    target = events[0].target
    if (
        ctx.project.has_custom_validation(target)
        or any(
            event.node.scope().qname() in ctx.execution.opaque_callbacks
            for event in events
        )
        or any(event.detail for event in events)  # explicit validation options
        or not all(
            event.inputs and target in event.inputs[0].validated for event in events
        )
    ):
        return
    yield event_hit(
        events[0], *(proof for event in events for proof in event.inputs[0].proof)
    )


@PERMISSION_RELOOKUP.check(EventKind.PERMISSION_LOOKUP)
def permission_relookup(events, ctx):
    established = [event for event in events if event.detail]
    if established:
        yield event_hit(established[0], established[0].detail)


@MISSING_GUARD.check(EventKind.ROUTE_SECURITY)
def missing_guard(events, ctx):
    unguarded = [event for event in events if event.detail and not event.inputs]
    if unguarded:
        yield event_hit(
            unguarded[0],
            "Route declares a permission but has no mounted guard",
            unguarded[0].context,
        )


def guarded_routes(ctx) -> frozenset[str]:
    """Request contexts with an authorization entry (an attached guard)."""
    return ctx.memo(
        "guarded_routes",
        lambda: frozenset(
            entry.context
            for entry in ctx.execution.entries
            if entry.phase == "authorization"
        ),
    )


def routes(ctx) -> dict[str, str]:
    """Request context -> mounted path, for contexts that run a handler."""
    return ctx.memo(
        "routes",
        lambda: {
            entry.context: entry.path
            for entry in ctx.execution.entries
            if entry.phase == "handler"
        },
    )


@UNGUARDED_WRITE.check(EventKind.WRITE)
@UNGUARDED_WRITE.check(EventKind.DATABASE)
def unguarded_write(events, ctx):
    writes = [
        event
        for event in events
        if event.kind == EventKind.WRITE
        or event.target.rsplit(".", 1)[-1] in v.SESSION_WRITES
    ]
    mounted, guarded = routes(ctx), guarded_routes(ctx)
    unguarded = [
        event
        for event in writes
        if event.context in mounted and event.context not in guarded
    ]
    if unguarded:
        paths = sorted({mounted[event.context] for event in unguarded})
        yield event_hit(
            unguarded[0],
            f"Write: {unguarded[0].target}",
            f"Unguarded routes: {', '.join(paths)}",
        )


@PATH_ANNOTATION.check(Handler)
def path_annotation(handler, ctx):
    # Mounted paths include router prefixes. Unconsumed URL slots need no
    # handler parameter; query and service arguments are out of scope.
    slots, entry = handler.slots, handler.entry
    for param in handler.params:
        if param.name not in slots:
            continue
        effective = annotation(ctx.project, param.annotation)
        if effective.marker == "PathParameter" and not effective.skipped:
            continue
        if effective.skipped:
            reason = "SkipValidation disables validation of this path parameter."
        elif effective.hidden_path and not effective.marker:
            reason = "PathParameter metadata is hidden inside a named 'type' alias."
        elif effective.marker:
            reason = f"{effective.marker} does not declare a path parameter."
        else:
            reason = "No effective Litestar PathParameter annotation was found."
        node = param.annotation or param.argument
        hint = param.annotation.as_string() if param.annotation else "<missing>"
        yield hit(
            node,
            f"Mounted path: {entry.path}",
            reason,
            *effective.evidence,
            message=f"Path parameter '{param.name}' requires an effective Litestar path annotation. {reason}",
            location=Location(
                entry.source.path,
                node.lineno or param.argument.lineno,
                entry.source.symbol,
            ),
            anchor=f"{param.name}: {hint}",
        )
