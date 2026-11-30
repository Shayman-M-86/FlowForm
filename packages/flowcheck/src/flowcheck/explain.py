"""What a hotspot measurement is made of, in words a reviewer can act on.

``hotspots.py`` says a function's ``inputs`` are 22 against a limit of 16; this
module says which 22 (four parameters, fifteen columns of five models, ...),
and what to do about that measurement in particular. Explanations are built
only for measurements at or near their limit.
"""

from collections import defaultdict

import networkx as nx
from astroid import nodes
from complexipy import code_complexity

from flowcheck import egraph, locality, structure
from flowcheck.flows import Point

SHOWN = 5  # names listed before "and N more"

FUNCTION_ADVICE = {
    "cognitive": "move the most nested decisions (the lines listed) into a named helper, or return early instead of nesting",
    "shape": "move one mechanism layer (the loop, the transaction, the error translation) into its own function",
    "concentration": "extract the concentrated lines into a function named for what they do",
    "overhead": "write the simpler forms, or compute a repeated value once",
    "conditions": "replace a chain of conditions with a lookup, or split the cases into separate functions",
    "reach": "check that everything calling it sets off belongs to one operation",
    "fan_out": "group calls that serve one purpose behind one step",
    "fan_in": "keep a widely used function small and stable: it is a contract",
    "inputs": "build the result in steps that each depend on fewer of these values (one per query part, say), so each step can be read on its own",
    "lines": "extract the longest statement or block into a function named for what it builds",
}
FILE_ADVICE = {
    "complexity": "split the most complex functions listed",
    "shape": "split the functions with stacked mechanisms",
    "functions": "move groups of related functions into their own module",
    "imports": "check that one file needs all of these; split it by what each part depends on",
    "consumers": "keep a widely imported file small and stable, or split it so consumers import only what they use",
    "external": "keep third-party packages behind the integration that owns them",
    "distance": "move the code nearer to what it imports, or the import nearer to its consumers",
    "cross_domain": "depend on another feature or layer through its public interface, or move the shared code",
    "lines": "split the file by responsibility",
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
    for item in code_complexity(project.sources[module]).functions:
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
        parts.append(f"{len(classes)} more classes ({listed(classes)})")
    if constants:
        parts.append(f"{len(constants)} module constants ({listed(constants)})")
    if results:
        parts.append(f"the results of {listed(results)}")
    return "; ".join(parts)


def longest_statement(function) -> tuple[int, int, int]:
    best = (0, function.fromlineno or 0, function.fromlineno or 0)
    for node in function.body:
        if isinstance(node, (nodes.Expr, nodes.Assign, nodes.Return, nodes.AnnAssign, nodes.If, nodes.With, nodes.AsyncWith, nodes.For, nodes.Try)):
            span = (node.tolineno or 0) - (node.fromlineno or 0) + 1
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
        shape = structure.profile(node)
        return (
            f"one path nests {' -> '.join(shape.densest)} (innermost at line {shape.densest_line}); "
            f"{shape.contexts} context managers open at once, {shape.exceptions} exception constructs, {shape.suspensions} awaits"
        )
    if metric == "concentration":
        region = structure.region(node)
        if region:
            return f"lines {region.start}-{region.end} hold {round(region.share * 100)}% of the function's weight in {region.statements} statements"
        return ""
    if metric == "overhead":
        found = egraph.analyse(project, node, effects.is_pure)
        forms = [f"`{expression.as_string()}` is `{form}` (line {expression.lineno})" for expression, _, _, form in found.simpler()]
        return "; ".join(forms[:3]) if forms else "the same side-effect-free values are computed more than once"
    if metric == "conditions":
        lines = sorted({point.line for point in flows.within(name, "guard")})
        return f"conditions at lines {listed(map(str, lines), 8)}"
    if metric == "reach":
        reached = sorted(set(nx.descendants(runs, name)) - {name})
        return f"calling it runs {listed(map(label, reached))}"
    if metric == "fan_out":
        return f"it calls {listed(sorted(map(label, runs.successors(name))))}"
    if metric == "fan_in":
        return f"called by {listed(sorted(map(label, runs.predecessors(name))))}"
    if metric == "inputs":
        return f"its result depends on {describe_inputs(flows.inputs(name))}"
    if metric == "lines":
        span, start, end = longest_statement(node)
        return f"lines {node.fromlineno}-{node.tolineno}; the longest statement spans lines {start}-{end} ({span} lines)"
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
    if metric == "lines":
        return f"{len(project.sources[module].splitlines())} lines"
    return ""
