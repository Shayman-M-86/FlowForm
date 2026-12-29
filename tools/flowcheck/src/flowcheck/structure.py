"""Structural execution complexity: how many execution mechanisms a function stacks.

Cognitive complexity counts decisions. A function can make almost none and still
be dense: ``for`` -> ``try`` -> ``with`` -> ``async with`` -> ``await`` around one
query asks the reader to hold four different execution mechanisms at once.
Four nested ``if``s have the same depth but one mechanism.

Mechanisms: branch (if), loop (for, while), async loop, try, context (with),
async context (async with), match. ``elif`` continues its ``if``.
An ``if`` without an ``else`` whose only statement exits (return, raise,
break or continue) is a guard, not an additional structural layer. Its
decisions, paths, exception translations and awaits are still measured.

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
    entropy        Shannon entropy, in bits, of the mechanisms on the densest
                   path: if/if/if/if is 0, for/try/with/async with is 2

Like the other scores, a heuristic for comparison, not a threshold.

Concentration (``region``) answers where, not how much. Every statement gets a
weight: a plain operation 1, a mechanism block more (``WEIGHT``), plus 1 per
await, exception translation or extra handler, and 2 per dynamic lookup
(``getattr``, ``__mro__``, ``sys.exception()``, ...). Nesting a different
mechanism adds 1 for that edge. A region is a run of consecutive statements in
one block with everything nested in them, a connected span of the source. Its
score is

    C(S) = (sum of statement and edge weights in S) / |S| ** ALPHA

over regions of ``REGION`` statements; the highest-scoring region is where the
function's complexity concentrates. ALPHA < 1 prefers a heavy region over one
heavy statement, without letting the whole function win by size alone.
"""

import math
from collections import Counter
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
    entropy: float  # bits, over the mechanisms on the densest path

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
            if (
                isinstance(statement, nodes.If)
                and not statement.orelse
                and len(statement.body) == 1
                and isinstance(statement.body[0], (nodes.Return, nodes.Raise, nodes.Break, nodes.Continue))
            ):
                continue
            kinds.add(current)
            here = (*path, current)
            if path and path[-1] != current:
                found["transitions"] += 1
            active = contexts + (len(statement.items) if isinstance(statement, (nodes.With, nodes.AsyncWith)) else 0)
            found["depth"] = max(found["depth"], len(here))
            found["contexts"] = max(found["contexts"], active)
            distinct = len(set(here))
            if distinct > found["path_kinds"]:
                found["path_kinds"], found["densest"] = distinct, here
                found["line"] = statement.lineno or 0
            for block in children(statement):
                walk(block, here, active)

    walk(function.body, (), 0)
    own = [node for node in function.nodes_of_class(nodes.NodeNG) if owner(node) is function]
    exceptions = sum(
        isinstance(node, (nodes.Try, nodes.TryStar, nodes.ExceptHandler)) or (isinstance(node, nodes.Raise) and node.cause is not None)
        for node in own
    )
    suspensions = sum(isinstance(node, (nodes.Await, nodes.AsyncWith, nodes.AsyncFor)) for node in own)
    operations = sum(isinstance(node, OPERATIONS) for node in own)
    blocks = sum(kind(node) is not None for node in own)
    path_kinds = found["path_kinds"]
    score = found["depth"] + 2 * max(path_kinds - 1, 0) + found["transitions"] + found["contexts"] + exceptions + suspensions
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
        entropy(found["densest"]),
    )


def entropy(items) -> float:
    counts = Counter(items)
    total = sum(counts.values())
    return round(-sum(n / total * math.log2(n / total) for n in counts.values()), 2) + 0.0


WEIGHT = {
    "branch": 1,
    "loop": 2,
    "async loop": 3,
    "try": 2,
    "context": 2,
    "async context": 3,
    "match": 2,
}
DYNAMIC_CALLS = {"getattr", "setattr", "delattr", "hasattr", "vars", "globals", "locals", "eval", "exec", "__import__"}
DYNAMIC_ATTRIBUTES = {"__mro__", "__dict__", "__class__", "__subclasses__", "__cause__", "__context__"}
INTERPRETER = {"exception", "exc_info", "_getframe"}  # sys.<name>()
ALPHA = 0.75
REGION = (3, 20)  # fewest and most statements in a region


@dataclass(frozen=True)
class Region:
    start: int
    end: int
    statements: int
    weight: int
    score: float
    share: float  # of the function's total weight

    def to_dict(self) -> dict:
        return asdict(self)


def expressions(statement):
    """The expression nodes a statement evaluates itself, not those of the
    statements nested in it."""
    pending = list(statement.get_children())
    while pending:
        node = pending.pop()
        if getattr(node, "is_statement", False) or isinstance(node, (nodes.MatchCase, nodes.Lambda, *FUNCTION, nodes.ClassDef)):
            continue
        yield node
        pending.extend(node.get_children())


def dynamic(node) -> bool:
    if isinstance(node, nodes.Attribute) and node.attrname in DYNAMIC_ATTRIBUTES:
        return True
    if not isinstance(node, nodes.Call):
        return False
    func = node.func
    if isinstance(func, nodes.Name):
        return func.name in DYNAMIC_CALLS
    return isinstance(func, nodes.Attribute) and func.attrname in INTERPRETER and isinstance(func.expr, nodes.Name) and func.expr.name == "sys"


def own_weight(statement) -> int:
    current = kind(statement)
    weight = WEIGHT.get(current, 1) if current else 1
    if isinstance(statement, (nodes.Try, nodes.TryStar)):
        weight += max(len(statement.handlers) - 1, 0) + bool(statement.finalbody)
    if isinstance(statement, nodes.Raise) and statement.cause is not None:
        weight += 1
    for node in expressions(statement):
        weight += 2 if dynamic(node) else isinstance(node, nodes.Await)
    return weight


def region(function) -> Region | None:
    """The most concentrated run of statements in a function (None when the
    function has fewer statements than a region)."""
    subtree: dict[int, tuple[int, int]] = {}  # id(statement) -> (weight, statements)
    blocks: list[list] = []

    def measure(statement, parent_kind: str | None) -> tuple[int, int]:
        current = kind(statement)
        weight = own_weight(statement) + (current is not None and parent_kind is not None and current != parent_kind)
        size = 1
        if current is not None:
            for block in children(statement):
                block = [item for item in block if not isinstance(item, (*FUNCTION, nodes.ClassDef))]
                if block:
                    blocks.append(block)
                for item in block:
                    w, n = measure(item, current)
                    weight, size = weight + w, size + n
        subtree[id(statement)] = (weight, size)
        return weight, size

    body = [item for item in function.body if not isinstance(item, (*FUNCTION, nodes.ClassDef))]
    total = sum(measure(item, None)[0] for item in body)
    blocks.append(body)
    fewest, most = REGION
    best = None
    for block in blocks:
        for i in range(len(block)):
            weight = size = 0
            for j in range(i, len(block)):
                w, n = subtree[id(block[j])]
                weight, size = weight + w, size + n
                if size > most:
                    break
                if size < fewest:
                    continue
                score = weight / size**ALPHA
                key = (round(score, 6), -size, -(block[i].lineno or 0))
                if best is None or key > best[0]:
                    best = (key, block[i], block[j], size, weight, score)
    if best is None:
        return None
    _, first, last, size, weight, score = best
    return Region(first.lineno or 0, last.tolineno or 0, size, weight, round(score, 2), round(weight / total, 2) if total else 0.0)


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
