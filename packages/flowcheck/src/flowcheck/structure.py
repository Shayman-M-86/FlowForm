"""Structural execution complexity: how many execution mechanisms a function stacks.

Cognitive complexity counts decisions. A function can make almost none and still
be dense: ``for`` -> ``try`` -> ``with`` -> ``async with`` -> ``await`` around one
query asks the reader to hold four different execution mechanisms at once.
Four nested ``if``s have the same depth but one mechanism.

Mechanisms: branch (if), loop (for, while), async loop, try, context (with),
async context (async with), match. ``elif`` continues its ``if``.

    depth          deepest nesting of mechanism blocks
    kinds          distinct mechanisms in the function
    path_kinds     most distinct mechanisms on one nesting path (the shape that
                   matters: for/try/with/async with is 4, if/if/if/if is 1)
    transitions    nestings where a block holds a different mechanism
    contexts       most context managers active at once (``async with a, b`` is 2)
    exceptions     try blocks, handlers and translations (``raise X from e``)
    suspensions    awaits, async with and async for
    operations     plain statements doing the work (calls, assignments, returns)
    overhead       mechanism blocks per operation
    score          depth + 2*(path_kinds-1) + transitions + contexts
                   + exceptions + suspensions

Like the other scores, a heuristic for comparison, not a threshold.
"""

from dataclasses import asdict, dataclass
from typing import Any

from astroid import nodes

from flowcheck.syntax import FUNCTION

KIND = {
    nodes.If: "branch",
    nodes.For: "loop",
    nodes.While: "loop",
    nodes.AsyncFor: "async loop",
    nodes.Try: "try",
    nodes.TryStar: "try",
    nodes.With: "context",
    nodes.AsyncWith: "async context",
    nodes.Match: "match",
}
OPERATIONS = (
    nodes.Expr,
    nodes.Assign,
    nodes.AnnAssign,
    nodes.AugAssign,
    nodes.Return,
    nodes.Raise,
)


@dataclass(frozen=True)
class Profile:
    depth: int
    kinds: int
    path_kinds: int
    transitions: int
    contexts: int
    exceptions: int
    suspensions: int
    operations: int
    overhead: float
    score: int
    densest: tuple[str, ...]  # the mechanisms on the path with the most kinds
    densest_line: int  # where that path's innermost block starts

    def to_dict(self) -> dict:
        return asdict(self) | {"densest": list(self.densest)}


def kind(node) -> str | None:
    return KIND.get(type(node))


def children(node) -> list[list]:
    """The statement blocks directly inside a mechanism block."""
    if isinstance(node, nodes.If):
        orelse = node.orelse
        if len(orelse) == 1 and isinstance(orelse[0], nodes.If):  # elif
            return [node.body, *children(orelse[0])]
        return [node.body, orelse]
    if isinstance(node, (nodes.Try, nodes.TryStar)):
        return [
            node.body,
            *(h.body for h in node.handlers),
            node.orelse,
            node.finalbody,
        ]
    if isinstance(node, nodes.Match):
        return [case.body for case in node.cases]
    return [node.body, getattr(node, "orelse", None) or []]


def profile(function) -> Profile:
    found: dict[str, Any] = {
        "depth": 0,
        "path_kinds": 0,
        "transitions": 0,
        "contexts": 0,
        "densest": (),
        "line": function.lineno or 0,
    }
    kinds: set[str] = set()

    def walk(statements, path: tuple[str, ...], contexts: int):
        for statement in statements:
            if isinstance(statement, (*FUNCTION, nodes.ClassDef)):
                continue  # nested definitions are profiled on their own
            current = kind(statement)
            if current is None:
                continue
            kinds.add(current)
            here = (*path, current)
            if path and path[-1] != current:
                found["transitions"] += 1
            active = contexts + (
                len(statement.items)
                if isinstance(statement, (nodes.With, nodes.AsyncWith))
                else 0
            )
            found["depth"] = max(found["depth"], len(here))
            found["contexts"] = max(found["contexts"], active)
            distinct = len(set(here))
            if distinct > found["path_kinds"]:
                found["path_kinds"], found["densest"] = distinct, here
                found["line"] = statement.lineno or 0
            for block in children(statement):
                walk(block, here, active)

    walk(function.body, (), 0)
    own = [
        node
        for node in function.nodes_of_class(nodes.NodeNG)
        if owner(node) is function
    ]
    exceptions = sum(
        isinstance(node, (nodes.Try, nodes.TryStar, nodes.ExceptHandler))
        or (isinstance(node, nodes.Raise) and node.cause is not None)
        for node in own
    )
    suspensions = sum(
        isinstance(node, (nodes.Await, nodes.AsyncWith, nodes.AsyncFor)) for node in own
    )
    operations = sum(isinstance(node, OPERATIONS) for node in own)
    blocks = sum(kind(node) is not None for node in own)
    path_kinds = found["path_kinds"]
    score = (
        found["depth"]
        + 2 * max(path_kinds - 1, 0)
        + found["transitions"]
        + found["contexts"]
        + exceptions
        + suspensions
    )
    return Profile(
        found["depth"],
        len(kinds),
        path_kinds,
        found["transitions"],
        found["contexts"],
        exceptions,
        suspensions,
        operations,
        round(blocks / operations, 2) if operations else float(blocks),
        score,
        found["densest"],
        found["line"],
    )


def owner(node):
    """The function a node belongs to (not a nested function or class)."""
    if isinstance(node, FUNCTION):
        if node.parent is None:
            return None
        scope = node.parent.scope()
    else:
        scope = node.scope()
    while scope is not None and not isinstance(scope, FUNCTION):
        if isinstance(scope, (nodes.Module, nodes.ClassDef)):
            return None
        scope = scope.parent.scope() if scope.parent else None
    return scope
