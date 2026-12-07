"""What a hotspot measurement is made of, in words a reviewer can act on.

``hotspots.py`` says a function's ``inputs`` are 22 against a limit of 16; this
module says which 22 (four parameters, fifteen columns of five models, ...),
and what to do about that measurement in particular. Explanations are built
only for measurements at or near their limit.
"""

from collections import defaultdict

import networkx as nx
from astroid import nodes

from flowcheck import codemetrics, locality
from flowcheck.flows import Point
from flowcheck.size import measure

SHOWN = 5  # names listed before "and N more"

FUNCTION_ADVICE = {
    "cognitive": "simplify nested decisions or return early; extract only a cohesive check or operation that makes the caller easier to follow",
    "shape": "simplify stacked mechanisms; keep ordinary transaction and await steps together unless a helper owns a substantial operation",
    "concentration": "simplify the concentrated region, or name it separately when it has a complete responsibility",
    "overhead": "write the simpler forms, or compute a repeated value once",
    "conditions": "remove redundant decisions or use a lookup for equivalent cases; moving checks into helpers does not remove their workload",
    "reach": "check that everything calling it sets off belongs to one operation",
    "fan_out": "group calls that serve one purpose behind one step",
    "fan_in": "keep a widely used function small and stable: it is a contract",
    "delegation": "inline isolated one-off checks or expressions where that clarifies the operation; retain helpers that encapsulate substantial work or reuse",
    "inputs": "build the result in steps that each depend on fewer of these values (one per query part, say), so each step can be read on its own",
    "tokens": "remove unnecessary syntax; retain descriptive names and readable layout, and extract only substantial or reusable work",
    "maintainability": "simplify the operation's branches and vocabulary; splitting the same work across definitions is not itself a simplification",
}
CLASS_ADVICE = {
    "depth": "flatten the hierarchy: inherit from the class that provides the behaviour, or compose instead of inheriting",
    "coupling": "split the class by the groups of types each part uses",
    "methods": "split the class along the groups of methods that share state",
    "tokens": "simplify the class or split it by responsibility, retaining descriptive names and readable layout",
}
FILE_ADVICE = {
    "complexity": "simplify the decisions in the functions listed; extract only substantial or reusable work",
    "shape": "simplify stacked mechanisms in the functions listed; keep cohesive transactions and guards together rather than extracting tiny helpers",
    "functions": "move groups of related functions into their own module",
    "imports": "check that one file needs all of these; split it by what each part depends on",
    "consumers": "keep a widely imported file small and stable, or split it so consumers import only what they use",
    "external": "keep third-party packages behind the integration that owns them",
    "distance": "move the code nearer to what it imports, or the import nearer to its consumers",
    "cross_domain": "depend on another feature or layer through its public interface, or move the shared code",
    "tokens": "simplify the file or split it by responsibility, retaining descriptive names and readable layout",
}


def listed(items, shown: int = SHOWN) -> str:
    items = list(items)
    if len(items) <= shown:
        return ", ".join(items)
    return f"{', '.join(items[:shown])} and {len(items) - shown} more"


def short(name: str) -> str:
    return name.rsplit(".", 1)[-1]


def label(name: str) -> str:
    """A function's name, with its class for a method (``Coordinator.__init__``)."""
    parts = name.split(".")
    return ".".join(parts[-2:]) if len(parts) > 1 and parts[-2][:1].isupper() else parts[-1]


def line_complexity(project, function) -> list[tuple[int, int]]:
    """(line, cognitive increment) for one function, largest first."""
    module = function.root().name
    qualified = function.qname().removeprefix(f"{module}.")
    for item in project.facts.complexity(module).functions:
        if item.name.replace("::", ".") == qualified:
            return sorted(((line.line, line.complexity) for line in item.line_complexities if line.complexity), key=lambda pair: (-pair[1], pair[0]))
    return []


def describe_inputs(points: list[Point]) -> str:
    parameters = [point.name for point in points if point.kind == "parameter"]
    columns: dict[str, list[str]] = defaultdict(list)
    for point in points:
        if point.kind == "field":
            columns[short(point.symbol)].append(point.name)
    classes = [short(point.symbol) for point in points if point.kind == "symbol" and short(point.symbol) not in columns]
    constants = [point.name for point in points if point.kind == "global"]
    results = [f"{label(point.symbol)}()" for point in points if point.kind == "return"]
    parts = []
    if parameters:
        parts.append(f"{len(parameters)} parameters ({', '.join(parameters)})")
    if columns:
        count = sum(len(names) for names in columns.values())
        grouped = [f"{cls}.{{{', '.join(sorted(names))}}}" if len(names) > 1 else f"{cls}.{names[0]}" for cls, names in sorted(columns.items())]
        parts.append(f"{count} attributes of {len(columns)} classes ({'; '.join(grouped)})")
    if classes:
        parts.append(f"{len(classes)} other names it reads ({listed(classes)})")
    if constants:
        parts.append(f"{len(constants)} module constants ({listed(constants)})")
    if results:
        parts.append(f"the results of {listed(results)}")
    return "; ".join(parts)


def largest_statement(function) -> tuple[int, int, int]:
    best = (0, function.fromlineno or 0, function.fromlineno or 0)
    for node in function.body:
        if isinstance(node, (nodes.Expr, nodes.Assign, nodes.Return, nodes.AnnAssign, nodes.If, nodes.With, nodes.AsyncWith, nodes.For, nodes.Try)):
            span = measure(node.as_string()).tokens
            if span > best[0]:
                best = (span, node.fromlineno or 0, node.tolineno or 0)
    return best


def function(project, graphs, name: str, metric: str, value, runs: nx.DiGraph, effects) -> str:
    node = project.functions[name]
    flows = graphs.flows
    if metric == "cognitive":
        lines = line_complexity(project, node)[:4]
        where = ", ".join(f"line {line} (+{amount})" for line, amount in lines)
        return f"decisions weighted by how deeply they are nested; the largest at {where}" if where else "decisions weighted by nesting"
    if metric == "shape":
        shape = project.facts.shape(node)
        return (
            f"one path nests {' -> '.join(shape.densest)} (innermost at line {shape.densest_line}); "
            f"{shape.contexts} context managers open at once, {shape.exceptions} exception constructs, {shape.suspensions} awaits"
        )
    if metric == "concentration":
        region = project.facts.region(node)
        if region:
            return f"lines {region.start}-{region.end} hold {round(region.share * 100)}% of the function's weight in {region.statements} statements"
        return ""
    if metric == "overhead":
        found = project.facts.saturated(node, effects.is_pure)
        forms = [f"`{expression.as_string()}` is `{form}` (line {expression.lineno})" for expression, _, _, form in found.simpler()]
        return "; ".join(forms[:3]) if forms else "the same side-effect-free values are computed more than once"
    if metric == "conditions":
        lines = sorted({point.line for point in flows.within(name, "guard")})
        return f"conditions at lines {listed(map(str, lines), 8)}"
    if metric == "reach":
        reached = sorted(set(nx.descendants(runs, name)) - {name})
        return f"effective reach score {value} across {len(reached)} functions (entry points plus deeper delegation): {listed(map(label, reached))}"
    if metric == "fan_out":
        return f"it calls {value} distinct interfaces; raw callees: {listed(sorted(map(label, runs.successors(name))))}"
    if metric == "fan_in":
        return f"called by {listed(sorted(map(label, runs.predecessors(name))))}"
    if metric == "delegation":
        contributions = project.facts.contributions
        targets = sorted(
            (target for target in runs.successors(name) if project.functions[target].root() is node.root()),
            key=lambda target: -contributions[target].delegation_cost,
        )
        return "same-module helper reading cost, reduced by body size, steps and reuse: " + listed(
            f"{label(target)} ({contributions[target].body_tokens} body tokens, {contributions[target].steps} steps, "
            f"{len(contributions[target].callers)} uses; cost {contributions[target].delegation_cost:.2f})"
            for target in targets
        )
    if metric == "inputs":
        return f"its result depends on {describe_inputs(flows.inputs(name))}"
    if metric == "maintainability":
        found = codemetrics.maintainability(node)
        return (
            f"{found.tokens} syntax tokens, cyclomatic complexity {found.cyclomatic}, Halstead volume {found.volume} "
            f"(difficulty {found.difficulty}); token-based maintainability, lower is worse"
        )
    if metric == "tokens":
        span, start, end = largest_statement(node)
        return f"{value} syntax tokens; the largest statement is at lines {start}-{end} ({span} tokens); layout, comments and docstrings excluded"
    return ""


def cls(project, name: str, metric: str) -> str:
    node = project.classes[name]
    if metric == "depth":
        _, chain = codemetrics.depth(project, name)
        return f"{short(name)} -> " + " -> ".join(short(item) for item in chain)
    if metric == "coupling":
        return f"it refers to {listed(map(short, codemetrics.coupled(project, node)), 10)}"
    if metric == "methods":
        return f"methods: {listed((item.name for item in node.body if isinstance(item, (nodes.FunctionDef, nodes.AsyncFunctionDef))), 10)}"
    if metric == "tokens":
        return f"{measure(node.as_string()).tokens} syntax tokens; layout, comments and docstrings excluded"
    return ""


def file(project, graphs, path: str, metric: str, function_values: dict) -> str:
    module = project.module_of[path]
    imports = [item for item in locality.imports(project, graphs.imports) if item.importer == path]
    if metric in {"complexity", "shape"}:
        key = "cognitive" if metric == "complexity" else "shape"
        own = sorted(((values[key], name) for name, values in function_values.items() if name.startswith(f"{module}.") and values[key]), reverse=True)
        return f"most from {listed(f'{label(name)} ({value})' for value, name in own)}"
    if metric == "functions":
        names = [short(name) for name in function_values if name.startswith(f"{module}.") and name.count(".") == module.count(".") + 1]
        return f"top-level functions: {listed(names, 8)}"
    if metric == "imports":
        return f"it imports {listed(sorted(item.imported for item in imports))}"
    if metric == "consumers":
        importers = sorted(item.importer for item in locality.imports(project, graphs.imports) if item.imported == path)
        return f"imported by {listed(importers)}"
    if metric == "external":
        packages = sorted(
            {imported.split(".")[0] for imported in project.graph.find_modules_directly_imported_by(module) if imported not in project.modules}
        )
        return f"third-party packages: {listed(packages, 10)}"
    if metric == "distance":
        furthest = max(imports, key=lambda item: item.distance, default=None)
        return f"its furthest import is {furthest.imported}, {furthest.distance} directory steps away" if furthest else ""
    if metric == "cross_domain":
        crossing = sorted(item.imported for item in imports if item.cross_domain)
        return f"it reaches into {listed(crossing)}"
    if metric == "tokens":
        return f"{measure(project.sources[module]).tokens} syntax tokens; layout, comments and docstrings excluded"
    return ""
