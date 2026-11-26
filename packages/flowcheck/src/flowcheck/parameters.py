"""Effective Litestar parameter metadata of a handler argument annotation.

Read from source without importing the app or evaluating helpers.
"""

from dataclasses import dataclass

import astroid
from astroid import nodes

from flowcheck import vocabulary as v
from flowcheck.syntax import definition


@dataclass(frozen=True)
class Annotation:
    # Litestar uses the first effective ParameterKwarg in flattened metadata.
    marker: str = ""
    skipped: bool = False
    hidden_path: bool = False
    evidence: tuple[str, ...] = ()


def annotation(project, node, seen=frozenset(), *, metadata=False) -> Annotation:
    """Resolve the effective parameter marker of an annotation expression.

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
        if target in v.PARAMETER_SOURCES:
            return Annotation(
                base.marker or v.PARAMETER_SOURCES[target],
                base.skipped,
                base.hidden_path,
                (*base.evidence, target),
            )
        if target == v.SKIP_VALIDATION:
            return Annotation(base.marker, True, base.hidden_path, base.evidence)
        if target not in v.ANNOTATED:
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
        if target in v.PARAMETER_MARKERS:
            return Annotation(
                marker=v.PARAMETER_MARKERS[target], evidence=(node.as_string(),)
            )
        if target == v.SKIP_VALIDATION_MARKER:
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
