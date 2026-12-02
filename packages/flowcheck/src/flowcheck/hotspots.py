"""Hotspots: functions and files that are high in many measurements at once.

Each measurement on its own is a weak signal: a long function can be simple, a
widely imported file can be stable. A spot that is high in several unrelated
categories at once is where change is hardest and riskiest. This module puts
every number FlowCheck computes side by side:

Functions
    cognitive     cognitive complexity (Complexipy)
    shape         structural execution complexity (structure.py)
    concentration score of its most concentrated region (structure.region):
                  where complexity piles up, not how much there is
    overhead      written cost of its expressions minus their cheapest
                  equivalent after equality saturation (egraph.py): repeated
                  and reducible computation
    conditions    conditions it contains (flows.py)
    reach         app functions calling it runs, directly or not (behaviour.py)
    fan_out       app functions it calls directly
    fan_in        app functions that call it directly
    inputs        values from outside its body its result depends on: its
                  parameters, the globals, fields and classes it reads, and the
                  app functions whose results it uses (flows.inputs)
    lines         length
    maintainability  Visual Studio's maintainability index, 0-100 (Halstead
                  volume, cyclomatic complexity and lines; codemetrics.py);
                  lower is worse, so at or below its limit is over

Classes
    depth         levels of inheritance above it
    coupling      distinct classes it refers to (Visual Studio's class coupling)
    methods       methods defined in it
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

Behaviours (each route, lifespan and the handling of a raised exception;
startup is the composition root and is left to create_app's own row)
    functions     app functions it runs (behaviour.py)
    files         files they live in
    cognitive     their summed cognitive complexity
    conditions    conditions in them
    mechanisms    separate callbacks the framework runs for it
    decisions     most times one exception's class is decided on while it is
                  handled: Litestar's handler lookup plus every isinstance,
                  MRO walk or class-keyed table in the callbacks
                  (failure_model.py; failure handling only)
    setup         what wires it up besides the callbacks: registering and
                  building functions, class-keyed tables (failure handling only)

A behaviour's complexity is spread over small pieces, so no function or file
measurement sees it: three tidy callbacks can still decide one exception's
class four times.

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

import networkx as nx

from flowcheck import behaviour, codemetrics, explain, failure_model, files, structure
from flowcheck.failure_model import Model
from flowcheck.failures import Pipeline
from flowcheck.graphs import Graphs
from flowcheck.semantic import contracts
from flowcheck.settings import tool_settings

LIMITS: dict[str, dict[str, float]] = {
    "functions": {
        "cognitive": 10,
        "shape": 12,
        "concentration": 4,
        "overhead": 4,
        "conditions": 6,
        "reach": 10,
        "fan_out": 8,
        "fan_in": 8,
        "inputs": 16,
        "lines": 50,
        "maintainability": 20,
    },
    "files": {
        "complexity": 20,
        "shape": 30,
        "functions": 15,
        "imports": 8,
        "consumers": 10,
        "external": 8,
        "distance": 6,
        "cross_domain": 5,
        "lines": 300,
    },
    "classes": {
        "depth": 5,
        "coupling": 20,
        "methods": 20,
        "lines": 300,
    },
    "behaviours": {
        # Every guarded route runs the authentication middleware, the
        # permission guard and its handler (3 mechanisms) across routes,
        # service and the two reviewed contracts, each counted as one file
        # (4 files; behaviour.py): files and mechanisms sit one above that
        # baseline, so only routes that add to it are flagged.
        "functions": 8,
        "files": 5,
        "cognitive": 15,
        "conditions": 8,
        "mechanisms": 4,
        "decisions": 3,
        "setup": 4,
    },
}
CATEGORIES = 3
# Measurements where a lower value is worse: at or below the limit is over.
LOWER_IS_WORSE = frozenset({"maintainability"})
NEAR = 0.75


def settings(project) -> tuple[dict[str, dict[str, float]], int]:
    configured = tool_settings(project.root, "flowcheck").get("hotspots", {})
    where = "[tool.flowcheck.hotspots]"
    if unexpected := configured.keys() - {"categories", *LIMITS}:
        raise ValueError(f"{where}: unknown keys {sorted(unexpected)}; expected categories, {', '.join(LIMITS)}")
    for unit, defaults in LIMITS.items():
        if unknown := configured.get(unit, {}).keys() - defaults.keys():
            raise ValueError(f"{where}.{unit}: unknown measurements {sorted(unknown)}; expected {', '.join(defaults)}")
    limits = {unit: {**defaults, **configured.get(unit, {})} for unit, defaults in LIMITS.items()}
    return limits, int(configured.get("categories", CATEGORIES))


def grade(values: dict[str, float], limits: dict[str, float]) -> dict[str, Any]:
    def share(name, limit):
        """How far towards its limit a value is: 1.0 at the limit."""
        value = values[name]
        return limit / max(value, 1) if name in LOWER_IS_WORSE else value / limit

    over = [name for name, limit in limits.items() if share(name, limit) >= 1]
    near = [name for name, limit in limits.items() if name not in over and share(name, limit) >= NEAR]
    load = round(sum(share(name, limit) for name, limit in limits.items()), 2)
    return {"over": over, "near": near, "load": load}


def regions(project) -> dict[str, structure.Region | None]:
    return {name: project.facts.region(function) for name, function in project.functions.items()}


def function_metrics(project, graphs: Graphs, found: dict[str, structure.Region | None], effects=None) -> dict[str, dict[str, float]]:
    flows = graphs.flows
    effects = effects or project.facts.effects
    graph = behaviour.runs(graphs)
    complexity = behaviour.function_complexity(project)
    metrics = {}
    for name, function in project.functions.items():
        reached = set(nx.descendants(graph, name)) - {name}
        metrics[name] = {
            "cognitive": complexity.get(name, 0),
            "shape": project.facts.shape(function).score,
            "concentration": region.score if (region := found[name]) else 0.0,
            "overhead": project.facts.saturated(function, effects.is_pure).overhead(),
            "conditions": len(flows.within(name, "guard")),
            "reach": len(reached),
            "fan_out": graph.out_degree(name),
            "fan_in": graph.in_degree(name),
            "inputs": len(flows.inputs(name)),
            "lines": (function.tolineno or 0) - (function.fromlineno or 0) + 1,
            "maintainability": codemetrics.maintainability(project, function).index,
        }
    return metrics


def file_metrics(project, graphs: Graphs, functions: dict) -> dict[str, dict[str, float]]:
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


def behaviour_metrics(project, graphs: Graphs, functions: dict) -> dict[str, dict[str, Any]]:
    """Every behaviour but startup, with its failure-model measurements."""
    pipeline = project.facts.pipeline
    graph = behaviour.runs(graphs)
    complexity = {name: values["cognitive"] for name, values in functions.items()}
    conditions = {name: values["conditions"] for name, values in functions.items()}
    units = contracts.reviewed_units(project)
    found = {}
    for item in behaviour.behaviours(project, graphs, pipeline):
        if item.name.startswith("startup:"):
            continue
        parts = behaviour.extent(project, graph, complexity, conditions, item.roots, units)
        values: dict[str, Any] = {name: parts[name] for name in ("functions", "files", "cognitive", "conditions", "mechanisms")}
        values["decisions"] = values["setup"] = 0
        detail: dict[str, Any] = {"entry_points": list(item.roots), "contracts": parts["contracts"], "anchor": project.functions[item.main]}
        if item.name.startswith("failure:"):
            detail |= failure_detail(project, pipeline, values)
        found[item.name] = {"metrics": values, **detail}
    return found


def failure_detail(project, pipeline: Pipeline, values: dict) -> dict[str, Any]:
    """The failure model's measurements: the exception whose class is decided
    on most often, each decision, and the wiring."""
    model = project.facts.memo(("failure-model", pipeline), lambda: Model(project, pipeline))
    paths = {cls.qname: failure_model.decisions(model, cls) for cls in model.universe.values()}
    # The class decided on most; among equals the most general, so it stands
    # for the rest (ApplicationError rather than one of its leaves).
    worst = max(paths, key=lambda name: (len(paths[name]), -len(model.universe[name].ancestry), name))
    wiring = failure_model.setup(model)
    values["decisions"], values["setup"] = len(paths[worst]), len(wiring)

    def describe(decision) -> str:
        if decision.node is None:
            return "Litestar: nearest handler by class"
        where = decision.where if decision.within == decision.where else f"{decision.where} (in {decision.within})"
        return f"{where} at line {decision.node.lineno}"

    return {
        "decided": worst,
        "decisions_detail": [describe(decision) for decision in paths[worst]],
        "setup_detail": wiring,
        # The first callback in source order, where the findings are reported.
        "anchor": min(
            (project.functions[p.function] for p in pipeline.participants),
            key=lambda node: (project.paths[node.root().name], node.lineno or 0),
        ),
    }


def table(project, graphs: Graphs, effects=None) -> dict[str, Any]:
    """Graded measurements for every function and file (no findings, no
    history): what the guard rules use."""
    limits, categories = settings(project)
    found = regions(project)
    functions = function_metrics(project, graphs, found, effects)
    file_values = file_metrics(project, graphs, functions)
    behaviours = behaviour_metrics(project, graphs, functions)
    effects = effects or project.facts.effects
    runs = behaviour.runs(graphs)

    def graded(values, unit, describe):
        row = {"metrics": values, **grade(values, limits[unit])}
        row["explanations"] = {metric: describe(metric) for metric in [*row["over"], *row["near"]]}
        return row

    return {
        "categories": categories,
        "limits": limits,
        "functions": {
            name: {
                **graded(
                    values,
                    "functions",
                    lambda metric, name=name, values=values: explain.function(project, graphs, name, metric, values[metric], runs, effects),
                ),
                "region": region.to_dict() if (region := found[name]) else None,
            }
            for name, values in functions.items()
        },
        "files": {
            path: graded(values, "files", lambda metric, path=path: explain.file(project, graphs, path, metric, functions))
            for path, values in file_values.items()
        },
        "classes": {
            name: graded(values, "classes", lambda metric, name=name: explain.cls(project, name, metric))
            for name, values in codemetrics.class_metrics(project).items()
        },
        "behaviours": {name: {**row, **grade(row["metrics"], limits["behaviours"])} for name, row in behaviours.items()},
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
    except OSError, subprocess.SubprocessError:
        return Counter()
    return Counter(line for line in output.splitlines() if line.endswith(".py"))


def report(project, findings) -> dict[str, Any]:
    graded = project.facts.hotspots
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
        "behaviours": rank(
            {
                "name": name,
                **{key: value for key, value in row.items() if key != "anchor"},
                "path": project.paths[row["anchor"].root().name],
                "hotspot": len(row["over"]) >= graded["categories"],
            }
            for name, row in graded["behaviours"].items()
        ),
        "classes": rank(
            {
                "name": name,
                "path": project.paths[project.classes[name].root().name],
                **row,
                "hotspot": len(row["over"]) >= graded["categories"],
            }
            for name, row in graded["classes"].items()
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
