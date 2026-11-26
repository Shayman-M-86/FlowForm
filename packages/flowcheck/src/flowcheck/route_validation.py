"""Manual request validation with generic exceptions in mounted route bodies."""

from astroid import nodes

from flowcheck.model import Diagnostic
from flowcheck.path_parameters import PATH_SLOTS, annotation, definition

GENERIC_ERRORS = {
    f"builtins.{name}"
    for name in (
        "ValueError",
        "TypeError",
        "RuntimeError",
        "AssertionError",
        "Exception",
    )
}
REQUEST_FIELDS = {"path_params", "query_params", "headers", "cookies"}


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
        and node.attrname in REQUEST_FIELDS
        and request_reference(project, node.expr, arguments)
    ):
        return {f"request.{node.attrname}"}
    if isinstance(
        node, (nodes.Lambda, nodes.FunctionDef, nodes.AsyncFunctionDef, nodes.ClassDef)
    ):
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
    if target in GENERIC_ERRORS:
        return target
    assigned = definition(project, expression)
    if isinstance(assigned, nodes.AssignName) and isinstance(
        assigned.parent, (nodes.Assign, nodes.AnnAssign)
    ):
        return exception_target(project, assigned.parent.value, seen | {id(expression)})
    return target


def analyse_route_validation(project, graph):
    findings = []
    for entry in graph.entries:
        if entry.phase != "handler":
            continue
        function = project.functions.get(entry.symbol)
        if function is None:
            continue
        args = [
            *function.args.posonlyargs,
            *function.args.args,
            *function.args.kwonlyargs,
        ]
        hints = [
            *function.args.posonlyargs_annotations,
            *function.args.annotations,
            *function.args.kwonlyargs_annotations,
        ]
        arguments = {id(argument): argument.name for argument in args}
        inputs = set(PATH_SLOTS.findall(entry.path)) | {"data"}
        inputs.update(
            argument.name
            for argument, hint in zip(args, hints)
            if annotation(project, hint).marker
        )
        for raised in function.nodes_of_class(nodes.Raise):
            if raised.scope() is not function:
                continue
            target = exception_target(project, raised.exc)
            if target not in GENERIC_ERRORS:
                continue
            conditions = []
            origins = set()
            parent = raised.parent
            while parent is not function and parent is not None:
                if isinstance(parent, nodes.If):
                    referenced = input_references(
                        project, parent.test, inputs, arguments
                    )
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
            findings.append(
                Diagnostic(
                    rule="FF-R3-005",
                    root_cause="R3",
                    path=entry.source.path,
                    line=raised.lineno,
                    column=(raised.col_offset or 0) + 1,
                    symbol=entry.source.symbol,
                    message=f"Route performs manual request validation by raising {error}; a generic exception can surface as HTTP 500.",
                    evidence=(
                        f"Mounted path: {entry.path}",
                        f"Request inputs: {', '.join(sorted(origins))}",
                        *(f"Guard: {condition}" for condition in conditions),
                        f"Raised exception: {target}",
                    ),
                    severity="error",
                    confidence="confirmed",
                    suggestion="Use Litestar parameter constraints or request-schema validators for input validation. Put business checks in the service and raise an application error with a central HTTP mapping.",
                    anchor=raised.as_string(),
                )
            )
    return findings
