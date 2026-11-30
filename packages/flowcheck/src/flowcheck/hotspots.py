"""Hotspots: functions and files that are high in many measurements at once.

Each measurement on its own is a weak signal: a long function can be simple, a
widely imported file can be stable. A spot that is high in several unrelated
categories at once is where change is hardest and riskiest. This module puts
every number FlowCheck computes side by side:

Functions
    cognitive     cognitive complexity (Complexipy)
    shape         structural execution complexity (structure.py)
    conditions    conditions it contains (flows.py)
    reach         app functions calling it runs, directly or not (behaviour.py)
    fan_out       app functions it calls directly
    fan_in        app functions that call it directly
    inputs        independent sources its result depends on (flows.py)
    lines         length

Files
    complexity    cognitive complexity of the whole file
    shape         summed structural complexity of its functions
    functions     functions defined in it
    imports       app files it imports (files.py)
    consumers     app files that import it
    external      external packages it imports
    distance      its furthest import (locality.py)
    cross_domain  imports into another feature or layer
    lines         length

Every category has a limit (``LIMITS``, overridable under
``[tool.flowcheck.hotspots]``). A value at or over its limit is *over*; at 75%
or more it is *near*. ``load`` sums value / limit over all categories, for
ranking. A spot over its limit in ``categories`` or more categories (default 3)
is a hotspot: FF-C-002 and FF-C-003 report it.

    [tool.flowcheck.hotspots]
    categories = 3
    functions = { cognitive = 12 }
    files = { lines = 400 }

The limits are fixed numbers, not percentiles of the project, so a hotspot
does not appear or disappear because unrelated code changed. ``changes``
(commits touching a file in the last 90 days) and ``findings`` are shown
alongside but never count towards a hotspot: they depend on history and on
the rules, not on the code's shape.
"""

import subprocess
from collections import Counter
from typing import Any

from flowcheck import behaviour, files, structure
from flowcheck.graphs import Graphs
from flowcheck.settings import tool_settings

LIMITS: dict[str, dict[str, int]] = {
    "functions": {
        "cognitive": 10,
        "shape": 12,
        "conditions": 6,
        "reach": 10,
        "fan_out": 8,
        "fan_in": 8,
        "inputs": 40,
        "lines": 50,
    },
    "files": {
        "complexity": 20,
        "shape": 30,
        "functions": 15,
        "imports": 8,
        "consumers": 10,
        "external": 8,
        "distance": 5,
        "cross_domain": 5,
        "lines": 300,
    },
}
CATEGORIES = 3
NEAR = 0.75


def settings(project) -> tuple[dict[str, dict[str, int]], int]:
    configured = tool_settings(project, "flowcheck").get("hotspots", {})
    limits = {
        unit: {**defaults, **configured.get(unit, {})}
        for unit, defaults in LIMITS.items()
    }
    return limits, int(configured.get("categories", CATEGORIES))


def grade(values: dict[str, int], limits: dict[str, int]) -> dict[str, Any]:
    over = [name for name, limit in limits.items() if values[name] >= limit]
    near = [
        name
        for name, limit in limits.items()
        if name not in over and values[name] >= NEAR * limit
    ]
    load = round(sum(values[name] / limit for name, limit in limits.items()), 2)
    return {"over": over, "near": near, "load": load}


def function_metrics(project, graphs: Graphs) -> dict[str, dict[str, int]]:
    flows = graphs.flows
    graph = behaviour.runs(graphs)
    complexity = behaviour.function_complexity(project)
    metrics = {}
    for name, function in project.functions.items():
        reached = set(behaviour.nx.descendants(graph, name)) - {name}
        metrics[name] = {
            "cognitive": complexity.get(name, 0),
            "shape": structure.profile(function).score,
            "conditions": len(flows.within(name, "guard")),
            "reach": len(reached),
            "fan_out": graph.out_degree(name),
            "fan_in": graph.in_degree(name),
            "inputs": len(flows.sources(flows.returns(name))),
            "lines": (function.tolineno or 0) - (function.fromlineno or 0) + 1,
        }
    return metrics


def file_metrics(project, graphs: Graphs, functions: dict) -> dict[str, dict[str, int]]:
    rows = files.measure(project, graphs.imports, [])
    shape: Counter[str] = Counter()
    for name, values in functions.items():
        shape[project.paths[project.functions[name].root().name]] += values["shape"]
    return {
        row["path"]: {
            "complexity": row["complexity"],
            "shape": shape[row["path"]],
            "functions": row["functions"],
            "imports": row["imports"],
            "consumers": row["consumers"],
            "external": row["external"],
            "distance": row["distance_max"],
            "cross_domain": row["cross_domain"],
            "lines": row["lines"],
        }
        for row in rows
    }


def table(project, graphs: Graphs) -> dict[str, Any]:
    """Graded measurements for every function and file (no findings, no
    history): what the guard rules use."""
    limits, categories = settings(project)
    functions = function_metrics(project, graphs)
    file_values = file_metrics(project, graphs, functions)
    return {
        "categories": categories,
        "limits": limits,
        "functions": {
            name: {"metrics": values, **grade(values, limits["functions"])}
            for name, values in functions.items()
        },
        "files": {
            path: {"metrics": values, **grade(values, limits["files"])}
            for path, values in file_values.items()
        },
    }


def changes(project) -> Counter[str]:
    """Commits touching each file under app/ in the last 90 days (empty
    outside a git checkout)."""
    try:
        output = subprocess.run(
            ["git", "log", "--since=90.days", "--format=", "--name-only", "--", "app"],
            cwd=project.root,
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return Counter()
    return Counter(line for line in output.splitlines() if line.endswith(".py"))


def report(project, findings) -> dict[str, Any]:
    graphs = Graphs(project, project.execution())
    graded = table(project, graphs)
    by_function: Counter[str] = Counter()
    by_file: Counter[str] = Counter()
    for finding in findings:
        by_file[finding.path] += 1
        module = project.module_of.get(finding.path)
        if module:
            by_function[f"{module}.{finding.symbol}"] += 1
    history = changes(project)

    def rank(rows):
        return sorted(rows, key=lambda row: (-len(row["over"]), -row["load"], row["name"]))

    return {
        "categories": graded["categories"],
        "limits": graded["limits"],
        "functions": rank(
            {
                "name": name,
                "path": project.paths[project.functions[name].root().name],
                **row,
                "hotspot": len(row["over"]) >= graded["categories"],
                "findings": by_function[name],
            }
            for name, row in graded["functions"].items()
        ),
        "files": rank(
            {
                "name": path,
                **row,
                "hotspot": len(row["over"]) >= graded["categories"],
                "findings": by_file[path],
                "changes": history[path],
            }
            for path, row in graded["files"].items()
        ),
    }
