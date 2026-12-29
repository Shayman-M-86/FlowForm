"""Behaviour complexity: how much has to be understood to follow one behaviour.

A function's cognitive complexity says how hard it is to read on its own. A
behaviour (one route, startup, a lifespan, handling a raised exception) spans
every function it runs, the files they live in, the conditions that steer it,
and the framework hand-offs between them. ``flowcheck complexity`` measures:

    functions     app functions the behaviour runs (its entry points and
                  everything they call, await, bind or inject)
    function_score  entry points plus a penalty for deeper delegation behind
                  them; a flat fan-out of exclusively owned helpers is free
    files         files those functions live in
    cognitive     summed cognitive complexity after separating pure rejection checks
    conditions    continuing conditions (if, while, match, except, assert, loops)
    validation    guard-only rejection checks, shown separately
    raw_cognitive, raw_conditions  original totals, retained for inspection
    depth         the longest call chain from an entry point
    mechanisms    separate entry points the framework calls for the behaviour
                  (a guard and a handler; three callbacks for one exception)
    findings      FlowCheck findings inside those functions

A reviewed security contract (semantic/contracts.py: authentication, the
permission guard, the machine client guard) counts as one function in one file and
one mechanism, not as everything it runs: a route relies on its guarantee the way it relies on a
library call. This holds only while every symbol of the contract is reviewed;
what a behaviour reaches of a changed contract counts as its own code (and the
guarantee it no longer has is reported by the security rules). The
contract's own functions are still scored by themselves (``functions`` below,
and hotspots), so its complexity is measured once, where it lives.

A reviewed failure translation (the same module: a provider's failures raised
as application errors) counts the same way, under the same pin. Its decisions
run only when a call fails: paths already leave out the exceptions a call may
raise, and a translation is the code that decides which one.

and combines them into one score (``shape``, reported alongside, is the
highest structural execution complexity among them: see structure.py):

    cognitive + conditions + 2*(function_score-1) + 3*(files-1)
              + 4*(mechanisms-1) + 2*depth + 5*findings

The weights are a heuristic, not a measurement of human effort: use the score
to compare behaviours and to see a change move it, never as a threshold. It
also scores each function by everything it reaches (``reach``): the effort of
understanding all that calling it causes. Grouping changes the function-count
term only: decisions, effects and findings in helpers remain visible.
"""

from collections import Counter
from dataclasses import dataclass
from typing import Any

import networkx as nx

from flowcheck.counting import FunctionCounter, forwarding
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


def counter(graphs: Graphs) -> FunctionCounter:
    def build():
        graph = runs(graphs)
        references = [
            (source, target) for source, target, data in graphs.calls.edges(data=True) if data.get("via") == "reference" and target in graph
        ]
        forwarders = [name for name, function in graphs.project.functions.items() if forwarding(function)]
        return FunctionCounter(graph, graphs.roots, references, forwarders)

    return graphs.project.facts.memo("function-counts", build)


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
    raw_complexity = function_complexity(project)
    decisions = {name: project.facts.decisions(function) for name, function in project.functions.items()}
    complexity = {name: profile.cognitive for name, profile in decisions.items()}
    conditions = {name: max(0, len(flows.within(name, "guard")) - decisions[name].conditions) for name in project.functions}
    shapes = {name: project.facts.shape(f) for name, f in project.functions.items()}
    located: Counter[str] = Counter()
    for finding in findings:
        module = project.module_of.get(finding.path)
        if module:
            located[f"{module}.{finding.symbol}"] += 1

    units = contracts.reviewed_units(project)
    counts = counter(graphs)

    def score(roots, units=None) -> dict:
        parts = extent(project, graph, complexity, conditions, roots, units)
        functions = parts.pop("runs")
        parts["raw_cognitive"] = sum(raw_complexity.get(name, 0) for name in functions)
        parts["raw_conditions"] = sum(len(flows.within(name, "guard")) for name in functions)
        parts["validation"] = sum(decisions[name].validation for name in functions)
        parts.update(counts.measure(set(functions), roots))
        parts["function_score"] += len(parts["contracts"])
        parts["boundary_count"] += len(parts["contracts"])
        parts["findings"] = sum(located[f] for f in functions)
        parts["score"] = (
            parts["cognitive"]
            + parts["conditions"]
            + WEIGHTS["functions"] * (parts["function_score"] - 1)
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


# Reading measures -------------------------------------------------------------------
#
# What it takes to follow a behaviour is not how many functions it runs: five
# named steps in a row read like a checklist, and inlining them would lower a
# function count while making the code worse. These measure what a reader has
# to hold instead.

# Operations that make a function do work of its own (operations.py).
WORK = frozenset({"read", "write", "acquire", "release", "global_state", "validation", "hidden_input"})
# CFG edges that do not open a new way through a function: exceptions any call
# may raise, and the repetition of a loop.
NOT_A_PATH = frozenset({"exception", "reraise", "back", "continue"})
PATH_CAP = 10**6


def paths(cfg) -> int:
    """Distinct ways through one function: each branch an ``if``, ``match`` or
    loop takes, and each explicit ``raise``, but not every exception a call may
    raise. A loop counts its body once."""
    graph = cfg.graph
    usable = [(a, b) for a, b in graph.edges if graph.edges[a, b]["kinds"] - NOT_A_PATH]
    dag = nx.DiGraph(usable)
    if "ENTRY" not in dag or not nx.is_directed_acyclic_graph(dag):
        return 1
    counts = {"ENTRY": 1}
    for node in nx.topological_sort(dag):
        if node == "ENTRY":
            continue
        counts[node] = min(PATH_CAP, sum(counts.get(source, 0) for source in dag.predecessors(node)))
    return max(1, sum(counts.get(end, 0) for end in ("EXIT", "RAISE")))


def does_work(project, name: str, complexity: dict) -> bool:
    """Whether reading a function adds something: a decision, or an operation
    with an effect (I/O, a resource, validation, global state). One-line
    hand-offs, dependency providers and pure vocabulary (``PERMISSIONS.all()``)
    do not."""
    if complexity.get(name, 0):
        return True
    return any(item.kind in WORK for item in project.facts.operations.of(name))


def indirection(graph: nx.DiGraph, roots, functions: set[str], working: set[str]) -> tuple[int, list[str]]:
    """The longest chain of calls from an entry point in which every counted
    hop does work: route -> service -> repository is 2 when the route only
    hands off."""
    memo: dict[str, tuple[int, list[str]]] = {}

    def longest(name: str, stack: frozenset[str]) -> tuple[int, list[str]]:
        if name in memo:
            return memo[name]
        best: tuple[int, list[str]] = (0, [])
        for target in graph.successors(name) if name in graph else ():
            if target in functions and target not in stack:
                found = longest(target, stack | {target})
                if found[0] > best[0]:
                    best = found
        own = name in working
        result = (best[0] + own, ([name] if own else []) + best[1])
        memo[name] = result
        return result

    return max((longest(root, frozenset({root})) for root in roots), default=(0, []), key=lambda item: item[0])


def written(project, functions: set[str]) -> dict[str, list]:
    """Table -> the write operations a behaviour performs on it (database
    writes attributed by their own statement, system.py)."""
    system = project.facts.system
    found: dict[str, list] = {}
    for name in sorted(functions):
        function = project.functions.get(name)
        for item in project.facts.operations.of(name):
            if item.kind != "write" or item.resource != "database" or item.target in project.functions:
                continue
            _, tables = system.statement_tables(item)
            if not tables and function is not None:
                tables = system.tables_named_in(function)
            for table in tables or [None]:
                found.setdefault(table.name if table else "database", []).append(item)
    return found
