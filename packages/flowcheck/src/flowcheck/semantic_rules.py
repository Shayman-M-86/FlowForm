"""Rule consumers of shared execution facts; no independent data-flow walks."""

from collections import defaultdict

from flowcheck.model import Diagnostic, ordered


def analyse_semantics(project, graph):
    findings = []

    def emit(event, rule, message, evidence, suggestion, error=False):
        findings.append(
            Diagnostic(
                rule,
                rule.split("-")[1],
                event.source.path,
                event.source.line,
                (event.node.col_offset or 0) + 1,
                event.source.symbol,
                message,
                tuple(dict.fromkeys([*evidence, *event.trace])),
                "error" if error else "warning",
                "confirmed" if error else "suspected",
                suggestion,
                event.node.as_string(),
            )
        )

    groups = defaultdict(list)
    for event in graph.events:
        groups[(event.kind, event.source.path, event.source.line, event.target)].append(
            event
        )
    for (kind, _, _, target), events in sorted(groups.items()):
        event = events[0]
        if kind == "validation":
            if (
                project.has_custom_validation(target)
                or any(
                    item.node.scope().qname() in graph.opaque_callbacks
                    for item in events
                )
                or any(item.detail for item in events)
                or not all(
                    item.inputs and target in item.inputs[0].validated
                    for item in events
                )
            ):
                continue
            emit(
                event,
                "FF-R5-001",
                "The same model guarantee reaches validation through every modeled invocation.",
                [proof for item in events for proof in item.inputs[0].proof],
                "Reuse the validated model after reviewing the modeled entry paths and any required custom behavior.",
            )
        elif kind == "read" and all(item.previous is not None for item in events):
            emit(
                event,
                "FF-R6-001",
                "Previously retrieved data remains available across the resolved execution path.",
                [f"Earlier read: {item.previous.source.describe()}" for item in events],
                "Reuse the available result when transaction and freshness requirements permit it.",
            )
        elif kind in {"retention", "cached_request"}:
            rule = "FF-R2-004" if kind == "cached_request" else "FF-R2-003"
            resource = any(
                set(fact.kinds) & {"session", "connection"} for fact in event.inputs
            )
            blocking = resource or kind == "cached_request"
            emit(
                event,
                rule,
                "An application-owned object retains an execution-scoped resource."
                if resource
                else "An application-owned object retains request-derived identity or authorization context.",
                [
                    event.detail,
                    *event.owner.origins,
                    *(origin for fact in event.inputs for origin in fact.origins),
                ],
                "Pass the resource to the operation that needs it; keep it out of shared state and provider caches."
                if blocking
                else "Investigate cross-request use; preserve intentional keyed caching with explicit freshness and scope contracts.",
                error=blocking,
            )
        elif kind == "construction":
            emit(
                event,
                "FF-R2-001",
                "A startup-owned dependency is reconstructed on a request or job path.",
                [target, event.context],
                "Construct it at startup and inject the existing instance.",
                error=True,
            )
        elif kind == "fork_resource":
            emit(
                event,
                "FF-R2-005",
                "The worker-local cache handle is constructed outside a worker lifespan.",
                [target, event.context],
                "Open SharedKeyCache in the worker application lifespan, after fork.",
                error=True,
            )
        elif kind == "missing_guard":
            emit(
                event,
                "FF-R5-004",
                "A mounted route declares a permission without a guard to enforce it.",
                [event.detail, event.context],
                "Attach the permission guard to the route or its mounted router.",
                error=True,
            )
        elif kind == "permission_lookup":
            emit(
                event,
                "FF-R5-002",
                "Permission data is retrieved again for an already authorized request resource.",
                [event.detail],
                "Investigate reusing the guard's grant; preserve any explicit requirement for fresher permission data.",
            )
    return ordered(findings)
