"""Per-file metrics: size, complexity, connections, locality and findings.

``flowcheck files`` reports, for every file under app/:

    lines, functions          size
    complexity                cognitive complexity of the whole file (Complexipy)
    most_complex              its most complex function and that function's score
    imports                   app files it imports at runtime (fan-out)
    external                  external packages it imports (litestar, sqlalchemy, ...)
    consumers                 app files that import it at runtime (fan-in)
    instability               imports / (imports + consumers): 0 means only depended
                              on (stable, costly to change), 1 means only depends
                              on others (free to change); None when unconnected
    distance_total, _max      directory distance of its imports (see locality.py)
    cross_domain              imports into another feature or layer
    composition_distance      import-chain distance from the app factory, or None
                              when the app factory never imports it
    errors, warnings          findings reported in the file

Like the project-wide metrics, these describe the code; none of them fails a
run.
"""

from collections import Counter

import networkx as nx
from complexipy import code_complexity

from flowcheck import architecture as a
from flowcheck import locality
from flowcheck.model import Diagnostic

NUMERIC = (
    "lines",
    "functions",
    "complexity",
    "imports",
    "external",
    "consumers",
    "instability",
    "distance_total",
    "distance_max",
    "cross_domain",
    "composition_distance",
    "errors",
    "warnings",
)


def measure(project, graph: nx.DiGraph, findings: list[Diagnostic]) -> list[dict]:
    imports = locality.imports(project, graph)
    outgoing: dict[str, list[locality.Import]] = {}
    consumers: dict[str, set[str]] = {}
    for item in imports:
        outgoing.setdefault(item.importer, []).append(item)
        consumers.setdefault(item.imported, set()).add(item.importer)
    composition = locality.composition(project, graph)
    severities = Counter((f.path, f.severity) for f in findings)
    rows = []
    for module, path in sorted(project.paths.items(), key=lambda item: item[1]):
        source = project.sources[module]
        complexity = code_complexity(source)
        hardest = max(complexity.functions, key=lambda f: f.complexity, default=None)
        out = outgoing.get(path, [])
        fan_in = len(consumers.get(path, ()))
        external = {
            imported.split(".")[0]
            for imported in project.graph.find_modules_directly_imported_by(module)
            if imported not in project.modules
        }
        rows.append(
            {
                "path": path,
                "role": a.role(path),
                "domain": a.domain(path),
                "lines": len(source.splitlines()),
                "functions": len(complexity.functions),
                "complexity": complexity.complexity,
                "most_complex": (
                    {"function": hardest.name, "complexity": hardest.complexity}
                    if hardest
                    else None
                ),
                "imports": len(out),
                "external": len(external),
                "consumers": fan_in,
                "instability": (
                    round(len(out) / (len(out) + fan_in), 2) if out or fan_in else None
                ),
                "distance_total": sum(item.distance for item in out),
                "distance_max": max((item.distance for item in out), default=0),
                "cross_domain": sum(item.cross_domain for item in out),
                "composition_distance": composition[path][0]
                if path in composition
                else None,
                "errors": severities[(path, "error")],
                "warnings": severities[(path, "warning")],
            }
        )
    return rows
