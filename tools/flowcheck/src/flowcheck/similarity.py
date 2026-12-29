"""Duplicated logic, found by comparing value-provenance graphs (flows.py).

Text and token clone detectors miss a copy whose variables were renamed or
whose statements were reordered. Provenance graphs do not change under either:
each function's points (parameters, definitions, calls, arguments, conditions,
returns and raises) and the globals, fields and symbols they read form a
labelled graph, with local names left out:

    parameter      its position, not its name
    definition     anonymous
    call           the callee
    argument       the callee's parameter
    guard          a condition (what it tests is in its incoming edges)
    return, raise  the kind (and the raised class)
    global, field, symbol   the name read

Weisfeiler-Lehman hashing (``networkx.weisfeiler_lehman_graph_hash``) gives
each graph a fingerprint that is equal for isomorphic graphs with equal labels,
so equal fingerprints are candidates for the same logic. Two granularities:

    function   the whole function
    slice      the backward slice of one return or raise inside it: the part
               of two otherwise different functions that derives the same
               result the same way

Small graphs are skipped (``FUNCTION`` and ``SLICE`` points): short functions
legitimately share shapes. A match is a candidate, not proof: hashing ignores
constants, so ``x + 1`` and ``x + 2`` match.
"""

import warnings
from dataclasses import dataclass

import networkx as nx

from flowcheck.flows import Flows, Point

FUNCTION = 12  # fewest points for a whole-function match
SLICE = 10  # fewest points for a slice match
LEAVES = {"symbol", "global", "field"}
ITERATIONS = 3


@dataclass(frozen=True)
class Fingerprint:
    function: str
    granularity: str  # "function" or "slice"
    anchor: Point  # the function's return point, or the slice's end
    size: int
    digest: str


def label(point: Point, positions: dict[str, int]) -> str:
    kind = point.kind
    if kind == "parameter":
        return f"parameter:{positions.get(point.name, -1)}"
    if kind == "definition":
        return "definition"
    if kind == "global":
        return f"global:{point.symbol}.{point.name}"
    if kind == "symbol":
        return f"symbol:{point.symbol}"
    if kind in {"call", "field", "argument", "raise"}:
        return f"{kind}:{point.name}"
    return kind


def positions(project, function: str) -> dict[str, int]:
    node = project.functions[function]
    names = [arg.name for arg in [*node.args.posonlyargs, *(node.args.args or []), *(node.args.kwonlyargs or [])]]
    return {name: index for index, name in enumerate(names)}


def graph(flows: Flows, points: set[Point], places: dict[str, int]) -> nx.DiGraph:
    found = nx.DiGraph()
    for point in points:
        found.add_node(point, label=label(point, places))
    for point in points:
        for source, _, data in flows.graph.in_edges(point, data=True):
            if source in points or source.kind in LEAVES:
                if source not in found:
                    found.add_node(source, label=label(source, places))
                found.add_edge(source, point, kind=data["kind"])
    return found


def digest(found: nx.DiGraph) -> str:
    with warnings.catch_warnings():  # notes that directed hashes changed in NetworkX 3.5
        warnings.simplefilter("ignore", UserWarning)
        return nx.weisfeiler_lehman_graph_hash(found, node_attr="label", edge_attr="kind", iterations=ITERATIONS)


def local_slice(flows: Flows, end: Point, inside: set[Point]) -> set[Point]:
    """``end``'s backward slice within its own function."""
    found, pending = {end}, [end]
    while pending:
        point = pending.pop()
        for source in flows.graph.predecessors(point):  # data and control
            if source in inside and source not in found:
                found.add(source)
                pending.append(source)
    return found


def fingerprints(project, flows: Flows) -> list[Fingerprint]:
    found = []
    for function in sorted(project.functions):
        points = set(flows.within(function))
        if not points:
            continue
        places = positions(project, function)
        if len(points) >= FUNCTION:
            found.append(Fingerprint(function, "function", flows.returns(function), len(points), digest(graph(flows, points, places))))
        for end in sorted(point for point in points if point.kind in {"return", "raise"} and point.path):
            part = local_slice(flows, end, points)
            if len(part) >= SLICE and len(part) < len(points):
                found.append(Fingerprint(function, "slice", end, len(part), digest(graph(flows, part, places))))
    return found


def duplicates(project, flows: Flows) -> list[list[Fingerprint]]:
    """Groups of equal fingerprints in different functions, first occurrence
    first. A slice inside a function that already matches as a whole is left
    out."""
    groups: dict[tuple[str, str], list[Fingerprint]] = {}
    for item in fingerprints(project, flows):
        groups.setdefault((item.granularity, item.digest), []).append(item)
    whole = {
        item.function
        for (granularity, _), items in groups.items()
        if granularity == "function" and len({i.function for i in items}) > 1
        for item in items
    }
    found = []
    for (granularity, _), items in sorted(groups.items()):
        if granularity == "slice":
            items = [item for item in items if item.function not in whole]
        by_function: dict[str, Fingerprint] = {}
        for item in items:
            by_function.setdefault(item.function, item)
        if len(by_function) > 1:
            found.append(sorted(by_function.values(), key=lambda item: (item.anchor.path, item.anchor.line, item.function)))
    return found
