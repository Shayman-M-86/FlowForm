"""Structural execution complexity: execution mechanisms stacked on one path."""

from flowcheck import structure
from flowcheck.registry import hit, rule
from flowcheck.sites import FunctionSite

STACKED = 4  # distinct mechanisms on one nesting path

STACKED_MECHANISMS = rule(
    "FF-C-001",
    root_cause=None,
    severity="warning",
    detection=f"A function nests {STACKED} or more different execution mechanisms (loop, try, with, async with, branch, match) on one path",
    message="Several different execution mechanisms are stacked around this code.",
    suggestion="Move a layer out: a helper that owns one mechanism (the retry loop, the transaction, the error translation), or a context manager combining them. If every layer is required, suppress with the reason.",
)


@STACKED_MECHANISMS.check(FunctionSite)
def stacked_mechanisms(site, ctx):
    shape = structure.profile(site.node)
    if shape.path_kinds < STACKED:
        return
    innermost = next(
        node
        for node in site.node.nodes_of_class(tuple(structure.KIND))
        if node.lineno == shape.densest_line
    )
    yield hit(
        innermost,
        f"One path nests {' -> '.join(shape.densest)}",
        f"{shape.contexts} context managers active at once, {shape.exceptions} exception "
        f"constructs, {shape.suspensions} suspension points around {shape.operations} operations",
    )
