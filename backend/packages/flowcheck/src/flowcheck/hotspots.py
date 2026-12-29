"""Hotspots: functions and files that are high in many measurements at once.

Each measurement on its own is a weak signal: a long function can be simple, a
widely imported file can be stable. A spot that is high in several unrelated
categories at once is where change is hardest and riskiest. This module puts
every number FlowCheck computes side by side:

Functions
    cognitive     cognitive complexity of continuing branches; pure rejection
                  checks are reported separately as validation
    raw_cognitive original Complexipy total, including rejection checks (informational)
    validation    guard-only rejection checks (informational)
    shape         structural execution complexity (structure.py)
    concentration score of its most concentrated region (structure.region):
                  where complexity piles up, not how much there is
    overhead      written cost of its expressions minus their cheapest
                  equivalent after equality saturation (egraph.py): repeated
                  and reducible computation
    conditions    conditions other than guard-only rejection checks (flows.py)
    raw_conditions all original conditions (informational)
    reach         effective function count below it: helpers behind one entry
                  point count together (raw_reach retains the actual count)
    fan_out       distinct interfaces it calls directly; private leaf helpers
                  in its own boundary are free (raw_fan_out retains the count)
    fan_in        app functions that call it directly
    delegation    reading cost of same-module helpers, reduced by executable
                  body tokens, meaningful steps and reuse (contribution.py)
    inputs        values from outside its body its result depends on: its
                  parameters, the globals, fields and classes it reads, and the
                  app functions whose results it uses (flows.inputs)
    tokens        normalized syntax tokens (layout and documentation excluded)
    maintainability  token-based maintainability, 0-100 (Halstead volume,
                  cyclomatic complexity and syntax tokens; codemetrics.py);
                  lower is worse, so at or below its limit is over

Classes
    depth         levels of inheritance above it
    coupling      distinct classes it refers to (Visual Studio's class coupling)
    methods       methods defined in it
    tokens        normalized syntax tokens (layout and documentation excluded)

Files
    complexity    cognitive complexity of the whole file
    shape         summed structural complexity of its functions
    functions     functions defined in it
    imports       app files it imports (files.py)
    consumers     app files that import it
    external      external packages it imports
    distance      its furthest import (locality.py)
    cross_domain  imports into another feature or layer
    tokens        normalized syntax tokens (layout and documentation excluded)

Behaviours (each route, lifespan and the handling of a raised exception;
startup is the composition root and is left to create_app's own row)
    function_score  inferred entry points plus deeper delegation behind them;
                  raw functions run remain visible without a count limit
    cognitive     continuing decisions throughout the implementation, weighted by nesting
    paths         ways a request continues through it; guard-only rejections
                  are counted separately, with original paths retained as raw_paths
    indirection   the longest working chain across inferred boundaries;
                  private implementation hops stay in raw_indirection;
                  one-line hand-offs and pure vocabulary are not working hops
    writes        tables it writes
    domains       architectural domains that code lives in, other than the
                  layers designed for sharing (repositories, capabilities,
                  models, integrations, database): its own feature, other
                  features, app/api, app/core. A feature laid out as routes,
                  service and repository is one; reusing a shared query is free
    mechanisms    callbacks the framework runs for it: its handler and its own
                  guards (dependency providers are how a handler receives its
                  services, not a separate hand-off)
    decisions     most times one exception's class is decided on while it is
                  handled: Litestar's handler lookup plus every isinstance,
                  MRO walk or class-keyed table in the callbacks
                  (failure_model.py; failure handling only)
    setup         what wires it up besides the callbacks: registering and
                  building functions, class-keyed tables (failure handling only)

A behaviour's complexity is spread over small pieces, so no function or file
measurement sees it: three tidy callbacks can still decide one exception's
class four times. Raw functions run and conditions are shown but not graded:
counting raw functions penalises decomposition (five named steps read like a
checklist, and inlining them would lower the count while making the code
worse).

A route is measured by what is its own. Middleware and guards that two or
more routes run (authentication, ``require_user``) are left out of each
route's row and measured once, in a "shared: ... (N routes)" row: adding a
guard every route uses then shows up once, not as a rise in every route.

Every category has a limit (``LIMITS``, overridable under
``[tool.flowcheck.hotspots]``). A value at or over its limit is *over*; at 75%
or more it is *near*. ``load`` sums value / limit over all categories, for
ranking, with related measurements counted only once.
All units warn for two independent over-limit signals or a
measurement at least 1.5 times its limit; modest excess in one signal remains
advisory. A spot over in ``categories`` independent signals (default 3) is a
hotspot.

    [tool.flowcheck.hotspots]
    categories = 3
    functions = { cognitive = 12 }
    files = { tokens = 2400 }

The limits are fixed numbers, not percentiles of the project, so a hotspot
does not appear or disappear because unrelated code changed. ``changes``
(commits touching a file in the last 90 days) and ``findings`` are shown
alongside but never count towards a hotspot: they depend on history and on
the rules, not on the code's shape.
"""

import subprocess
from collections import Counter
from dataclasses import asdict
from typing import Any

import networkx as nx

from flowcheck import architecture, behaviour, codemetrics, explain, failure_model, files, structure
from flowcheck.failure_model import Model
from flowcheck.failures import Pipeline
from flowcheck.graphs import Graphs
from flowcheck.semantic import contracts
from flowcheck.settings import tool_settings
from flowcheck.size import measure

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
        "delegation": 4,
        "inputs": 16,
        "tokens": 300,
        "maintainability": 20,
    },
    "files": {
        "complexity": 60,
        "shape": 60,
        "functions": 15,
        "imports": 8,
        "consumers": 10,
        "external": 8,
        "distance": 6,
        "cross_domain": 5,
        "tokens": 1800,
    },
    "classes": {
        "depth": 5,
        "coupling": 20,
        "methods": 20,
        "tokens": 1800,
    },
    "behaviours": {
        # What a reader must hold to follow a behaviour (behaviour.py): its
        # decisions, its ways through, the longest chain of calls that each do
        # work, the tables it writes, the domains it reaches and the framework
        # hand-offs it adds. A route is measured without the middleware and
        # guards other routes share. The function score is graded; raw
        # functions run are reported without a limit.
        "function_score": 10,
        "cognitive": 15,
        "paths": 10,
        "indirection": 4,
        "delegation": 4,
        "writes": 6,
        "domains": 3,
        "mechanisms": 3,
        "decisions": 3,
        "setup": 4,
    },
}
CATEGORIES = 3
# Measurements where a lower value is worse: at or below the limit is over.
LOWER_IS_WORSE = frozenset({"maintainability"})
NEAR = 0.75
SEVERE = 1.5
# Related measurements corroborate one cause, rather than voting several
# times for the same branching, structure, size or navigation problem.
RELATED = {
    "functions": {
        "cognitive": "decisions",
        "conditions": "decisions",
        "shape": "structure",
        "concentration": "structure",
        "tokens": "size",
        "maintainability": "size",
        "reach": "coupling",
        "fan_out": "coupling",
    },
    "behaviours": {"cognitive": "control_flow", "paths": "control_flow", "function_score": "navigation", "indirection": "navigation"},
    "files": {"imports": "coupling", "external": "coupling", "distance": "coupling", "cross_domain": "coupling"},
}


def settings(project) -> tuple[dict[str, dict[str, float]], int]:
    configured = tool_settings(project.root, "flowcheck").get("hotspots", {})
    where = "[tool.flowcheck.hotspots]"
    if unexpected := configured.keys() - {"categories", "unlimited", *LIMITS}:
        raise ValueError(f"{where}: unknown keys {sorted(unexpected)}; expected categories, unlimited, {', '.join(LIMITS)}")
    for pattern, names in configured.get("unlimited", {}).items():
        if not isinstance(names, list) or (unknown := set(names) - LIMITS["files"].keys()):
            raise ValueError(f"{where}.unlimited: {pattern!r} must list file measurements; expected {', '.join(LIMITS['files'])}")
    for unit, defaults in LIMITS.items():
        if unknown := configured.get(unit, {}).keys() - defaults.keys():
            raise ValueError(f"{where}.{unit}: unknown measurements {sorted(unknown)}; expected {', '.join(defaults)}")
    limits = {unit: {**defaults, **configured.get(unit, {})} for unit, defaults in LIMITS.items()}
    return limits, int(configured.get("categories", CATEGORIES))


def unlimited(project) -> dict[str, tuple[str, ...]]:
    """File pattern -> file measurements not graded for matching files
    (``[tool.flowcheck.hotspots.unlimited]``): still measured and shown, never
    over or near a limit. For files whose role makes the measurement
    meaningless, such as a shared vocabulary every layer imports."""
    configured = tool_settings(project.root, "flowcheck").get("hotspots", {})
    return {pattern: tuple(names) for pattern, names in configured.get("unlimited", {}).items()}


def exempt(path: str, patterns: dict[str, tuple[str, ...]]) -> set[str]:
    return {name for pattern, names in patterns.items() if architecture.matches(path, [pattern]) for name in names}


def grade(values: dict[str, float], limits: dict[str, float]) -> dict[str, Any]:
    def share(name, limit):
        """How far towards its limit a value is: 1.0 at the limit."""
        value = values[name]
        return limit / max(value, 1) if name in LOWER_IS_WORSE else value / limit

    over = [name for name, limit in limits.items() if share(name, limit) >= 1]
    near = [name for name, limit in limits.items() if name not in over and share(name, limit) >= NEAR]
    load = round(sum(share(name, limit) for name, limit in limits.items()), 2)
    return {"over": over, "near": near, "load": load}


def assess(values: dict[str, float], limits: dict[str, float], unit: str, categories: int) -> dict[str, Any]:
    """Keep modest excess advisory; warn for independent signals or severity.

    Every unit uses the strongest measurement per related group for ranking
    and the same warning threshold.
    """
    row = grade(values, limits)
    related = RELATED.get(unit, {})
    ratios = {name: limit / max(values[name], 1) if name in LOWER_IS_WORSE else values[name] / limit for name, limit in limits.items()}
    groups: dict[str, float] = {}
    for name, ratio in ratios.items():
        group = related.get(name, name)
        groups[group] = max(groups.get(group, 0), ratio)
    signals = [name for name, ratio in groups.items() if ratio >= 1]
    severe = [name for name, ratio in ratios.items() if ratio >= SEVERE]
    hotspot = len(signals) >= categories
    actionable = hotspot or len(signals) >= 2 or bool(severe)
    return {
        **row,
        "load": round(sum(groups.values()), 2),
        "signals": signals,
        "severe": severe,
        "hotspot": hotspot,
        "actionable": actionable,
    }


def regions(project) -> dict[str, structure.Region | None]:
    return {name: project.facts.region(function) for name, function in project.functions.items()}


def function_metrics(project, graphs: Graphs, found: dict[str, structure.Region | None], effects=None) -> dict[str, dict[str, float]]:
    flows = graphs.flows
    effects = effects or project.facts.effects
    graph = behaviour.runs(graphs)
    counts = behaviour.counter(graphs)
    complexity = behaviour.function_complexity(project)
    contributions = project.facts.contributions
    metrics = {}
    for name, function in project.functions.items():
        decisions = project.facts.decisions(function)
        metrics[name] = {
            "cognitive": decisions.cognitive,
            "raw_cognitive": complexity.get(name, 0),
            "validation": decisions.validation,
            "raw_conditions": len(flows.within(name, "guard")),
            "shape": project.facts.shape(function).score,
            "concentration": region.score if (region := found[name]) else 0.0,
            "overhead": project.facts.saturated(function, effects.is_pure).overhead(),
            "conditions": max(0, len(flows.within(name, "guard")) - decisions.conditions),
            "reach": counts.function(name)["function_score"] - 1,
            "fan_out": counts.function(name)["fan_out"],
            "fan_in": graph.in_degree(name),
            "delegation": round(
                sum(
                    contributions[target].delegation_cost for target in graph.successors(name) if project.functions[target].root() is function.root()
                ),
                2,
            ),
            "inputs": len(flows.inputs(name)),
            "tokens": measure(function.as_string()).tokens,
            "maintainability": codemetrics.maintainability(function).index,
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
            "tokens": row["tokens"],
        }
        for row in rows
    }


# Request phases whose entry points routes share: the authentication
# middleware and guards. One run by two or more routes is measured once, as its
# own row, instead of being charged to every route that runs it.
SHARED_PHASES = frozenset({"authentication", "authorization"})


def shared_entries(graphs: Graphs, behaviours) -> dict[str, int]:
    """Middleware and guards run by two or more routes, with how many."""
    phases = {entry.symbol: entry.phase for entry in graphs.execution.entries if entry.context.startswith("request:")}
    counts: Counter[str] = Counter(root for item in behaviours if is_route(item) for root in set(item.roots) if phases.get(root) in SHARED_PHASES)
    return {root: count for root, count in counts.items() if count >= 2}


def is_route(item) -> bool:
    return item.name.split(" ", 1)[0] in {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}


# Layers Claude.md designates for sharing: shared queries (repositories),
# reusable functionality (capabilities), shared data structures (models),
# external providers (integrations) and database infrastructure (database).
SHARED_LAYERS = frozenset({"app/repositories", "app/capabilities", "app/models", "app/integrations", "app/database"})


def domains(project, parts: dict) -> list[str]:
    """The architectural domains (a feature package or layer: app/features/x,
    app/models, app/api, ...) a behaviour's code lives in, reviewed units
    included."""
    paths = [project.paths[project.functions[name].root().name] for name in parts["runs"]]
    for unit in parts["contracts"]:
        symbol = next(iter(contracts.all_units()[unit]))
        if symbol in project.functions:
            paths.append(project.paths[project.functions[symbol].root().name])
    return sorted({architecture.domain(path) for path in paths})


def behaviour_metrics(project, graphs: Graphs, functions: dict) -> dict[str, dict[str, Any]]:
    """Every behaviour but startup, with its failure-model measurements.

    A route is measured by what is its own: middleware and guards that other
    routes run too are left out of its row and measured once, as a "shared:"
    row. Dependency providers count as its functions but not as mechanisms:
    injection is how every handler receives its services, not an extra hand-off.
    Spread is counted in architectural domains, not files, so a feature laid
    out as routes, service, repository and dependencies is one domain.
    Working depth uses visible interfaces; decision workload and effects retain
    the full implementation. Local helper reading cost accounts for substance
    and reuse, without treating every function boundary as equally costly."""
    pipeline = project.facts.pipeline
    graph = behaviour.runs(graphs)
    complexity = {name: values["cognitive"] for name, values in functions.items()}
    conditions = {name: values["conditions"] for name, values in functions.items()}
    units = contracts.reviewed_units(project)
    counts = behaviour.counter(graphs)
    phases = {entry.symbol: entry.phase for entry in graphs.execution.entries if entry.context.startswith("request:")}
    items = [item for item in behaviour.behaviours(project, graphs, pipeline) if not item.name.startswith("startup:")]
    shared = shared_entries(graphs, items)
    found = {}

    def measured(roots, mechanisms: int) -> tuple[dict, dict]:
        parts = behaviour.extent(project, graph, complexity, conditions, roots, units)
        parts.update(counts.measure(set(parts["runs"]), roots))
        parts["function_score"] += len(parts["contracts"])
        parts["boundary_count"] += len(parts["contracts"])
        own = set(parts["runs"])
        raw_ways = {name: behaviour.paths(project.facts.cfg(project.functions[name])) for name in own if name in project.functions}
        ways = {name: project.facts.decisions(project.functions[name]).paths for name in raw_ways}
        working = {name for name in own if behaviour.does_work(project, name, complexity)}
        raw_depth, raw_chain = behaviour.indirection(graph, [root for root in roots if root in own], own, working)
        owners = {name: group["entry_point"] for group in parts["function_groups"] for name in group["functions"]}
        interfaces = nx.DiGraph()
        interfaces.add_nodes_from(owners.values())
        interfaces.add_edges_from(
            (owners[source], owners[target])
            for source, target in graph.edges
            if source in owners and target in owners and owners[source] != owners[target]
        )
        visible = set(interfaces)
        depth, chain = behaviour.indirection(
            interfaces, [owners[root] for root in roots if root in owners], visible, {owners[name] for name in working}
        )
        writes = behaviour.written(project, own)
        values: dict[str, Any] = {
            "function_score": parts["function_score"],
            # A named interface can improve local readability, but cannot
            # erase the decisions made by its private implementation.
            "cognitive": parts["cognitive"],
            "paths": 1 + sum(count - 1 for count in ways.values()),
            "indirection": depth,
            "delegation": round(sum(functions[name]["delegation"] for name in own), 2),
            "writes": len(writes),
            # Shared layers are where the architecture puts code to be shared:
            # reaching them is the design, not sprawl.
            "domains": len([domain for domain in domains(project, parts) if domain not in SHARED_LAYERS]),
            "mechanisms": mechanisms,
            "decisions": 0,
            "setup": 0,
            # Shown, not graded: counting functions penalises decomposition.
            "functions": parts["functions"],
            "conditions": parts["conditions"],
            "validation": sum(functions[name]["validation"] for name in own),
            "raw_cognitive": sum(functions[name]["raw_cognitive"] for name in own),
        }
        parts["detail"] = {
            "function_groups": parts["function_groups"],
            "boundary_count": parts["boundary_count"],
            "nesting_penalty": parts["nesting_penalty"],
            "raw_cognitive": sum(functions[name]["raw_cognitive"] for name in own),
            "raw_paths": 1 + sum(count - 1 for count in raw_ways.values()),
            "raw_indirection": raw_depth,
            "visible_cognitive": sum(complexity.get(name, 0) for name in visible),
            "visible_paths": 1 + sum(ways[name] - 1 for name in visible),
            "raw_paths_detail": [
                f"{explain.label(name)} {count}" for name, count in sorted(raw_ways.items(), key=lambda item: -item[1]) if count > 1
            ],
            "raw_indirection_detail": [explain.label(name) for name in raw_chain],
            "paths_detail": [f"{explain.label(name)} {count}" for name, count in sorted(ways.items(), key=lambda item: -item[1]) if count > 1],
            "indirection_detail": [explain.label(name) for name in chain],
            "writes_detail": sorted(writes),
        }
        return values, parts

    for item in items:
        roots = list(item.roots)
        mechanisms = len({units.get(root, root) for root in roots})
        if is_route(item):
            roots = [root for root in roots if root not in shared]
            mechanisms = len({units.get(root, root) for root in roots if phases.get(root) != "dependency"})
        values, parts = measured(roots, mechanisms)
        detail: dict[str, Any] = {
            "entry_points": roots,
            "shared": sorted(set(item.roots) - set(roots)),
            "contracts": parts["contracts"],
            "domains_detail": domains(project, parts),
            "anchor": project.functions[item.main],
            **parts["detail"],
        }
        if item.name.startswith("failure:"):
            detail |= failure_detail(project, pipeline, values)
        found[item.name] = {"metrics": values, **detail}
    for root, count in sorted(shared.items()):
        values, parts = measured([root], 1)
        name = f"shared: {explain.label(root)} ({count} routes)"
        found[name] = {
            "metrics": values,
            "entry_points": [root],
            "shared": [],
            "contracts": parts["contracts"],
            "domains_detail": domains(project, parts),
            "anchor": project.functions[root],
            **parts["detail"],
        }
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
    free = unlimited(project)
    found = regions(project)
    functions = function_metrics(project, graphs, found, effects)
    file_values = file_metrics(project, graphs, functions)
    behaviours = behaviour_metrics(project, graphs, functions)
    effects = effects or project.facts.effects
    runs = behaviour.runs(graphs)

    def graded(values, unit, describe, ungraded: frozenset[str] | set[str] = frozenset()):
        row = {
            "metrics": values,
            "ungraded": sorted(ungraded),
            **assess(values, {name: limit for name, limit in limits[unit].items() if name not in ungraded}, unit, categories),
        }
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
                    {"tokens"} if name == architecture.APP_FACTORY else frozenset(),
                ),
                "region": region.to_dict() if (region := found[name]) else None,
                "raw_reach": len(nx.descendants(runs, name)),
                "raw_fan_out": runs.out_degree(name),
                "function_groups": behaviour.counter(graphs).function(name)["function_groups"],
                "contribution": {**asdict(project.facts.contributions[name]), "delegation_cost": project.facts.contributions[name].delegation_cost},
            }
            for name, values in functions.items()
        },
        "files": {
            path: graded(values, "files", lambda metric, path=path: explain.file(project, graphs, path, metric, functions), exempt(path, free))
            for path, values in file_values.items()
        },
        "classes": {
            name: graded(values, "classes", lambda metric, name=name: explain.cls(project, name, metric))
            for name, values in codemetrics.class_metrics(project).items()
        },
        "behaviours": {name: {**row, **assess(row["metrics"], limits["behaviours"], "behaviours", categories)} for name, row in behaviours.items()},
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
        return sorted(rows, key=lambda row: (-row["actionable"], -len(row["signals"]), -row["load"], row["name"]))

    return {
        "categories": graded["categories"],
        "limits": graded["limits"],
        "functions": rank(
            {
                "name": name,
                "path": project.paths[project.functions[name].root().name],
                **row,
                "findings": by_function[name],
            }
            for name, row in graded["functions"].items()
        ),
        "behaviours": rank(
            {
                "name": name,
                **{key: value for key, value in row.items() if key != "anchor"},
                "path": project.paths[row["anchor"].root().name],
            }
            for name, row in graded["behaviours"].items()
        ),
        "classes": rank(
            {
                "name": name,
                "path": project.paths[project.classes[name].root().name],
                **row,
            }
            for name, row in graded["classes"].items()
        ),
        "files": rank(
            {
                "name": path,
                **row,
                "findings": by_file[path],
                "changes": history[path],
            }
            for path, row in graded["files"].items()
        ),
    }
