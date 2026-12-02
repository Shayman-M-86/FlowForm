"""Behaviour complexity: how much has to be understood to follow one behaviour.

A function's cognitive complexity says how hard it is to read on its own. A
behaviour (one route, startup, a lifespan, handling a raised exception) spans
every function it runs, the files they live in, the conditions that steer it,
and the framework hand-offs between them. ``flowcheck complexity`` measures:

    functions     app functions the behaviour runs (its entry points and
                  everything they call, await, bind or inject)
    files         files those functions live in
    cognitive     their summed cognitive complexity (Complexipy)
    conditions    conditions in them (if, while, match, except, assert, loops)
    depth         the longest call chain from an entry point
    mechanisms    separate entry points the framework calls for the behaviour
                  (a guard and a handler; three callbacks for one exception)
    findings      FlowCheck findings inside those functions

A reviewed security contract (semantic/contracts.py: authentication, the
permission guard, the service guard) counts as one function in one file and
one mechanism, not as everything it runs: a route relies on its guarantee the way it relies on a
library call. This holds only while every symbol of the contract is reviewed;
what a behaviour reaches of a changed contract counts as its own code (and the
guarantee it no longer has is reported by the security rules). The
contract's own functions are still scored by themselves (``functions`` below,
and hotspots), so its complexity is measured once, where it lives.

and combines them into one score (``shape``, reported alongside, is the
highest structural execution complexity among them: see structure.py):

    cognitive + conditions + 2*(functions-1) + 3*(files-1)
              + 4*(mechanisms-1) + 2*depth + 5*findings

The weights are a heuristic, not a measurement of human effort: use the score
to compare behaviours and to see a change move it, never as a threshold. It
also scores each function by everything it reaches (``reach``): the effort of
understanding all that calling it causes.
"""

from collections import Counter
from dataclasses import dataclass
from typing import Any

import networkx as nx

from flowcheck.failures import Pipeline
from flowcheck.graphs import RUNS, Graphs
from flowcheck.semantic import contracts

WEIGHTS = {"functions": 2, "files": 3, "mechanisms": 4, "depth": 2, "findings": 5}


@dataclass(frozen=True)
class Behaviour:
    name: str
    roots: tuple[str, ...]
    primary: str = ""  # the route handler, for a request; else the first root

    @property
    def main(self) -> str:
        return self.primary or self.roots[0]


def function_complexity(project) -> dict[str, int]:
    scores = {}
    for module, source in project.sources.items():
        for function in project.facts.complexity(module).functions:
            scores[f"{module}.{function.name.replace('::', '.')}"] = function.complexity
    return scores


def runs(graphs: Graphs) -> nx.DiGraph:
    """What runs what: calls resolved in the flow graph (every function,
    including callbacks the framework calls) plus the execution model's call,
    binding and injection edges (dependency providers)."""
    functions = graphs.project.functions
    graph = nx.DiGraph()
    graph.add_nodes_from(functions)
    for source, target, data in graphs.calls.edges(data=True):
        if data.get("via") in RUNS and source in functions and target in functions:
            graph.add_edge(source, target)
    flows = graphs.flows
    for callee, calls in flows.callers.items():
        for call in calls:
            if call.symbol in functions and callee in functions:
                graph.add_edge(call.symbol, callee)
    return graph


def behaviours(project, graphs: Graphs, pipeline: Pipeline) -> list[Behaviour]:
    grouped: dict[str, list[str]] = {}
    handlers: dict[str, str] = {}
    for entry in graphs.execution.entries:
        if entry.symbol not in project.functions:
            continue
        if entry.context.startswith("request:"):
            _, method, rest = entry.context.split(":", 2)
            path = rest.rsplit(":", 1)[0]
            name = f"{method.upper()} {path}"
        else:
            name = f"{entry.phase}: {entry.symbol}"
        grouped.setdefault(name, [])
        if entry.phase == "handler":
            handlers.setdefault(name, entry.symbol)
        if entry.symbol not in grouped[name]:
            grouped[name].append(entry.symbol)
    found = [Behaviour(name, tuple(roots), handlers.get(name, "")) for name, roots in sorted(grouped.items())]
    participants = tuple(dict.fromkeys(p.function for p in pipeline.participants))
    if participants:
        found.append(Behaviour("failure: a raised exception", participants))
    return found


def extent(project, graph: nx.DiGraph, complexity: dict, conditions: dict, roots, units: dict[str, str] | None = None) -> dict[str, Any]:
    """What one behaviour (its entry points ``roots``) runs and how much of it.

    ``units`` maps each symbol of a reviewed security contract to its unit
    (contracts.reviewed_units). Reaching one counts the unit once, as one
    function in one file, and nothing it runs: following the behaviour relies
    on the reviewed guarantee, not on reading its implementation. Its entry
    points count as one mechanism. Code the behaviour also reaches outside the
    unit still counts."""
    units = units or {}
    functions: set[str] = set()
    used: set[str] = set()
    depth = 0
    for root in roots:
        if root in units:
            used.add(units[root])
            continue
        lengths = {root: 0}
        frontier = [root]
        while frontier:
            following = []
            for node in frontier:
                for target in graph.successors(node):
                    if target in units:
                        used.add(units[target])
                    elif target not in lengths:
                        lengths[target] = lengths[node] + 1
                        following.append(target)
            frontier = following
        functions |= set(lengths)
        depth = max(depth, *lengths.values())
    return {
        "functions": len(functions) + len(used),
        "files": len({project.functions[f].root().name for f in functions}) + len(used),
        "cognitive": sum(complexity.get(f, 0) for f in functions),
        "conditions": sum(conditions[f] for f in functions),
        "depth": depth,
        # Entry points inside one unit (a guard's factory and its call) are one
        # hand-off to it.
        "mechanisms": len({units.get(root, root) for root in roots}),
        "runs": sorted(functions),
        "contracts": sorted(used),
    }


def measure(project, findings) -> dict:
    graphs = project.facts.graph
    flows = graphs.flows
    pipeline = project.facts.pipeline
    graph = runs(graphs)
    complexity = function_complexity(project)
    conditions = {name: len(flows.within(name, "guard")) for name in project.functions}
    shapes = {name: project.facts.shape(f) for name, f in project.functions.items()}
    located: Counter[str] = Counter()
    for finding in findings:
        module = project.module_of.get(finding.path)
        if module:
            located[f"{module}.{finding.symbol}"] += 1

    units = contracts.reviewed_units(project)

    def score(roots, units=None) -> dict:
        parts = extent(project, graph, complexity, conditions, roots, units)
        functions = parts.pop("runs")
        parts["findings"] = sum(located[f] for f in functions)
        parts["score"] = (
            parts["cognitive"]
            + parts["conditions"]
            + WEIGHTS["functions"] * (parts["functions"] - 1)
            + WEIGHTS["files"] * (parts["files"] - 1)
            + WEIGHTS["mechanisms"] * (parts["mechanisms"] - 1)
            + WEIGHTS["depth"] * parts["depth"]
            + WEIGHTS["findings"] * parts["findings"]
        )
        parts["shape"] = max(shapes[f].score for f in functions)
        parts["runs"] = sorted(functions)
        return parts

    return {
        "behaviours": [
            {
                "behaviour": item.name,
                "entry_points": list(item.roots),
                **score(item.roots, units),
            }
            for item in behaviours(project, graphs, pipeline)
        ],
        "functions": [
            {
                "function": name,
                **score((name,)),
                "shape": shapes[name].score,
                "structure": shapes[name].to_dict(),
            }
            for name in sorted(project.functions)
        ],
    }
