"""Effective Litestar path markers on parameters of actually mounted handlers."""

import re
from dataclasses import dataclass

import astroid
from astroid import nodes

from flowcheck.model import Diagnostic

PATH_SLOTS = re.compile(r"\{([A-Za-z_]\w*)(?::[^{}]+)?\}")
ANNOTATED = {"typing.Annotated", "typing_extensions.Annotated"}
MARKERS = {
    f"litestar.params.{name}": name
    for name in (
        "PathParameter",
        "QueryParameter",
        "HeaderParameter",
        "CookieParameter",
        "Parameter",
    )
}
SOURCES = {
    f"litestar.params.From{name}": f"{name}Parameter"
    for name in ("Path", "Query", "Header", "Cookie")
}


@dataclass(frozen=True)
class Annotation:
    # Litestar uses the first effective ParameterKwarg in flattened metadata.
    marker: str = ""
    skipped: bool = False
    hidden_path: bool = False
    evidence: tuple[str, ...] = ()


def definition(project, node):
    if isinstance(node, nodes.Name):
        _, definitions = node.lookup(node.name)
        if len(definitions) == 1 and not isinstance(
            definitions[0], (nodes.ImportFrom, nodes.Import)
        ):
            return definitions[0]
    symbol = project.resolve(node)
    module, _, name = symbol.rpartition(".")
    definitions = (
        project.modules[module].locals.get(name, [])
        if module in project.modules
        else []
    )
    return definitions[0] if len(definitions) == 1 else None


def annotation(project, node, seen=frozenset(), *, metadata=False):
    """Read source metadata without importing app or evaluating helpers.

    Named PEP 695 aliases are deliberately opaque here: the supported Litestar
    signature parser does not lift ParameterKwarg metadata out of those aliases.
    Assignment aliases flatten like the Annotated expression they reference.
    """
    if node is None or id(node) in seen:
        return Annotation()
    seen = seen | {id(node)}
    if isinstance(node, nodes.Const) and isinstance(node.value, str):
        if metadata:
            return Annotation()
        try:
            expression = astroid.extract_node(node.value)
        except astroid.AstroidError, SyntaxError, ValueError:
            return Annotation()
        if not isinstance(expression, nodes.NodeNG):
            return Annotation()
        expression.parent = node.parent
        return annotation(project, expression, seen)
    if isinstance(node, nodes.Subscript):
        if metadata:
            return Annotation()
        target = project.resolve(node.value)
        items = node.slice.elts if isinstance(node.slice, nodes.Tuple) else [node.slice]
        base = annotation(project, items[0], seen)
        if target in SOURCES:
            return Annotation(
                base.marker or SOURCES[target],
                base.skipped,
                base.hidden_path,
                (*base.evidence, target),
            )
        if target == "litestar.params.SkipValidation":
            return Annotation(base.marker, True, base.hidden_path, base.evidence)
        if target not in ANNOTATED:
            return Annotation()
        marker, skipped = base.marker, base.skipped
        evidence = list(base.evidence)
        for item in items[1:]:
            effective = annotation(project, item, seen, metadata=True)
            marker = marker or effective.marker
            skipped |= effective.skipped
            evidence.extend(effective.evidence)
        return Annotation(marker, skipped, base.hidden_path, tuple(evidence))
    if isinstance(node, nodes.Call):
        if not metadata:
            return Annotation()
        target = project.resolve(node.func)
        if target in MARKERS:
            return Annotation(marker=MARKERS[target], evidence=(node.as_string(),))
        if target == "litestar.params.SkipValidationMarker":
            return Annotation(skipped=True)
        return Annotation()
    assigned = definition(project, node)
    if not isinstance(assigned, nodes.AssignName):
        return Annotation()
    parent = assigned.parent
    if isinstance(parent, (nodes.Assign, nodes.AnnAssign, nodes.TypeAlias)):
        result = annotation(project, parent.value, seen, metadata=metadata)
        location = f"{project.paths[parent.root().name]}:{parent.lineno}"
        if isinstance(parent, nodes.TypeAlias):
            return Annotation(
                hidden_path=result.hidden_path or result.marker == "PathParameter",
                evidence=(f"Named type alias {assigned.name} at {location}",),
            )
        return Annotation(
            result.marker,
            result.skipped,
            result.hidden_path,
            (f"Assignment alias {assigned.name} at {location}", *result.evidence),
        )
    return Annotation()


def analyse_path_parameters(project, graph):
    """Reuse semantic discovery so router prefixes and real mounts define scope."""
    findings = []
    for entry in graph.entries:
        if entry.phase != "handler":
            continue
        function = project.functions.get(entry.symbol)
        if function is None:
            continue
        names = set(PATH_SLOTS.findall(entry.path))
        arguments = [
            *function.args.posonlyargs,
            *function.args.args,
            *function.args.kwonlyargs,
        ]
        annotations = [
            *function.args.posonlyargs_annotations,
            *function.args.annotations,
            *function.args.kwonlyargs_annotations,
        ]
        for argument, hint in zip(arguments, annotations):
            if argument.name not in names:
                continue  # Unconsumed URL slots need no handler parameter.
            effective = annotation(project, hint)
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
            node = hint or argument
            findings.append(
                Diagnostic(
                    rule="FF-R5-005",
                    root_cause="R5",
                    path=entry.source.path,
                    line=node.lineno or argument.lineno,
                    column=(node.col_offset or 0) + 1,
                    symbol=entry.source.symbol,
                    message=f"Path parameter '{argument.name}' requires an effective Litestar path annotation. {reason}",
                    evidence=(
                        f"Mounted path: {entry.path}",
                        reason,
                        *effective.evidence,
                    ),
                    severity="error",
                    confidence="confirmed",
                    suggestion="Use FromPath[T], Annotated[T, PathParameter(...)], or an assignment alias such as PathDatabaseId = Annotated[DatabaseId, PathParameter(gt=0)].",
                    anchor=f"{argument.name}: {hint.as_string() if hint else '<missing>'}",
                )
            )
    return findings
