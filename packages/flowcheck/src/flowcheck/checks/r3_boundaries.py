"""R3: execution-boundary and responsibility violations."""

from astroid import nodes

from flowcheck import architecture as a
from flowcheck import vocabulary as v
from flowcheck.graphs import type_checking_only
from flowcheck.parameters import annotation
from flowcheck.registry import Location, hit, rule
from flowcheck.sites import CallSite, Handler, ImportSite
from flowcheck.syntax import FUNCTION, definition

BOUNDARY_IMPORT = rule(
    "FF-R3-001",
    root_cause="R3",
    severity="error",
    detection="Capabilities import API/worker/HTTP mechanisms; integrations import API/features/workers; shared models import API/features/workers/HTTP mechanisms",
    message="Dependency crosses an execution boundary.",
    suggestion="Keep execution-specific wiring in api/ or workers/; extract only shared functionality.",
)
PERMISSION_IN_BUSINESS = rule(
    "FF-R3-002",
    root_cause="R3",
    severity="error",
    detection="Feature business logic calls permission resolution or verification in the existing API permission modules",
    message="Permission resolution or verification occurs in feature business logic.",
    suggestion="Perform the check in the attached permission guard and pass the required context.",
)
REPOSITORY_COMMIT = rule(
    "FF-R3-003",
    root_cause="R3",
    severity="error",
    detection="A repository commits an `AsyncSession`, annotated or inferred by the type server",
    message="Repository commits a caller-owned transaction.",
    suggestion="Let the feature service or worker workflow decide when to commit.",
)
HTTP_ERROR_IN_BUSINESS = rule(
    "FF-R3-004",
    root_cause="R3",
    severity="error",
    detection="Feature business logic constructs a recognized Litestar HTTP exception",
    message="Feature business logic constructs an HTTP error.",
    suggestion="Raise an application error and map it centrally in api/errors.py.",
)
MANUAL_ROUTE_VALIDATION = rule(
    "FF-R3-005",
    root_cause="R3",
    severity="error",
    detection="A mounted route guards request input and explicitly raises a generic built-in exception",
    message="Route performs manual request validation by raising a generic exception; a generic exception can surface as HTTP 500.",
    suggestion="Use Litestar parameter constraints or request-schema validators for input validation. Put business checks in the service and raise an application error with a central HTTP mapping.",
)

IMPORT_CYCLE = rule(
    "FF-R3-006",
    root_cause="R3",
    severity="warning",
    detection="Runtime imports form a cycle between two features, or between modules",
    message="Runtime imports form a cycle.",
    suggestion="Break the cycle: move what both sides need into a shared model or capability, or invert one dependency. TYPE_CHECKING imports do not count.",
)


@BOUNDARY_IMPORT.check(ImportSite)
def boundary_import(site, ctx):
    boundary = a.boundary(site.module)
    if boundary and any(a.inside(site.imported, layer) for layer in boundary.forbids):
        yield hit(
            site.node, f"{site.module} imports {site.imported}", symbol="<module>"
        )


@IMPORT_CYCLE.check(ImportSite)
def import_cycle(site, ctx):
    graphs = ctx.graph
    if type_checking_only(site.node):
        return
    source, target = a.feature_of(site.module), a.feature_of(site.imported)
    if source and target and source < target:
        cycle = graphs.cycle(graphs.features, source, target)
        if cycle:
            yield hit(
                site.node,
                "Features depend on each other: " + " -> ".join(cycle),
                f"{site.module} imports {site.imported}",
                message="Two features import each other.",
                symbol="<module>",
            )
            return
    # One report per module cycle: at the imports of its first module.
    component = graphs.module_cycle(site.module)
    if site.imported in component and site.module == min(component):
        cycle = graphs.cycle(graphs.imports, site.module, site.imported)
        yield hit(site.node, "Import cycle: " + " -> ".join(cycle), symbol="<module>")


@PERMISSION_IN_BUSINESS.check(CallSite)
def permission_in_business(call, ctx):
    # Grant data and permission constants are ordinary typed inputs; only calls
    # performing permission resolution or verification count.
    if a.is_feature_business(call.module) and a.is_permission_operation(call.target):
        yield hit(
            call.node,
            f"Call resolves to {call.target}",
            "API guards own request authorization.",
        )


@REPOSITORY_COMMIT.check(CallSite)
def repository_commit(call, ctx):
    func = call.node.func
    if (
        a.is_repository_module(call.module)
        and isinstance(func, nodes.Attribute)
        and func.attrname == "commit"
        and ctx.project.operation(call.node) == "database"
    ):
        yield hit(call.node, f"{func.as_string()} commits an AsyncSession.")


@HTTP_ERROR_IN_BUSINESS.check(CallSite)
def http_error_in_business(call, ctx):
    if a.is_feature_business(call.module) and call.target in v.HTTP_EXCEPTIONS:
        yield hit(call.node, f"Resolved exception: {call.target}")


# FF-R3-005 ---------------------------------------------------------------------


def request_reference(project, node, arguments, seen=frozenset()):
    if node is None or id(node) in seen or not isinstance(node, nodes.Name):
        return False
    assigned = definition(project, node)
    if assigned is None:
        return False
    if id(assigned) in arguments:
        return arguments[id(assigned)] in {"request", "connection"}
    if isinstance(assigned.parent, (nodes.Assign, nodes.AnnAssign)):
        return request_reference(
            project, assigned.parent.value, arguments, seen | {id(node)}
        )
    return False


def input_references(project, node, inputs, arguments, seen=frozenset()):
    """Follow local aliases to known boundary inputs; no guarantee is invented."""
    if node is None or id(node) in seen:
        return set()
    seen = seen | {id(node)}
    if isinstance(node, nodes.Name):
        assigned = definition(project, node)
        if assigned is None:
            return set()
        if id(assigned) in arguments:
            name = arguments[id(assigned)]
            return {name} if name in inputs else set()
        if isinstance(assigned, nodes.AssignName) and isinstance(
            assigned.parent, (nodes.Assign, nodes.AnnAssign)
        ):
            return input_references(
                project, assigned.parent.value, inputs, arguments, seen
            )
        return set()
    if (
        isinstance(node, nodes.Attribute)
        and node.attrname in v.REQUEST_FIELDS
        and request_reference(project, node.expr, arguments)
    ):
        return {f"request.{node.attrname}"}
    if isinstance(node, (nodes.Lambda, *FUNCTION, nodes.ClassDef)):
        return set()
    return set().union(
        *(
            input_references(project, child, inputs, arguments, seen)
            for child in node.get_children()
        )
    )


def exception_target(project, expression, seen=frozenset()):
    if expression is None or id(expression) in seen:
        return ""
    if isinstance(expression, nodes.Call):
        return project.resolve(expression.func)
    target = project.resolve(expression)
    if target in v.GENERIC_ERRORS:
        return target
    assigned = definition(project, expression)
    if isinstance(assigned, nodes.AssignName) and isinstance(
        assigned.parent, (nodes.Assign, nodes.AnnAssign)
    ):
        return exception_target(project, assigned.parent.value, seen | {id(expression)})
    return target


@MANUAL_ROUTE_VALIDATION.check(Handler)
def manual_route_validation(handler, ctx):
    project, function, entry = ctx.project, handler.function, handler.entry
    arguments = {id(param.argument): param.name for param in handler.params}
    inputs = set(handler.slots) | {"data"}
    inputs.update(
        param.name
        for param in handler.params
        if annotation(project, param.annotation).marker
    )
    for raised in function.nodes_of_class(nodes.Raise):
        if raised.scope() is not function:
            continue
        target = exception_target(project, raised.exc)
        if target not in v.GENERIC_ERRORS:
            continue
        conditions, origins = [], set()
        parent = raised.parent
        while parent is not function and parent is not None:
            if isinstance(parent, nodes.If):
                referenced = input_references(project, parent.test, inputs, arguments)
                if referenced:
                    conditions.append(parent.test.as_string())
                    origins.update(referenced)
                # An outer input-dependent branch does not make an inner
                # infrastructure/invariant check into request validation.
                break
            parent = parent.parent
        if not conditions:
            continue
        error = target.removeprefix("builtins.")
        yield hit(
            raised,
            f"Mounted path: {entry.path}",
            f"Request inputs: {', '.join(sorted(origins))}",
            *(f"Guard: {condition}" for condition in conditions),
            f"Raised exception: {target}",
            message=f"Route performs manual request validation by raising {error}; a generic exception can surface as HTTP 500.",
            location=Location(entry.source.path, raised.lineno, entry.source.symbol),
        )
