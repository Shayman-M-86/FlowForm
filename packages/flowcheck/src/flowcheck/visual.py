"""An interactive diagram of the analysis: ``flowcheck visualize``.

Writes one HTML page holding everything flowcheck knows about the project:

* Execution: per route, startup, lifespan hook or worker, the functions that
  run, the libraries they call and the semantic events they record, coloured
  by lifetime. Findings sit on the functions they are reported in.
* Modules: runtime imports between ``app`` modules grouped by layer and
  feature, with import cycles highlighted.

The page loads Cytoscape.js from a CDN; the data is embedded, so the file can
be opened directly or shared.
"""

import json
from datetime import UTC, datetime
from importlib.resources import files

import networkx as nx

from flowcheck import architecture as a
from flowcheck.graphs import RUNS, Graphs
from flowcheck.model import Diagnostic
from flowcheck.semantic.model import EventKind

# Events drawn as nodes; route security is shown as route metadata instead.
DRAWN_EVENTS = frozenset(EventKind) - {EventKind.ROUTE_SECURITY}


def build(project, findings: list[Diagnostic]) -> dict:
    execution = project.execution()
    graphs = Graphs(project, execution)
    definitions = {**project.functions, **project.classes}

    def qualified(path: str, symbol: str) -> str:
        module = project.module_of.get(path, "")
        if not module or symbol in {"", "<module>"}:
            return module
        return f"{module}.{symbol}"

    nodes: dict[str, dict] = {}
    edges: dict[tuple, dict] = {}
    lifetimes: dict[str, dict[str, str]] = {}

    def node(name: str, **extra) -> None:
        if name in nodes:
            nodes[name].update({k: v for k, v in extra.items() if v})
            return
        definition = definitions.get(name)
        app_owned = definition is not None or a.inside(name, a.APP)
        nodes[name] = {
            "id": name,
            "label": short(name),
            "kind": "library" if not app_owned else "function",
            "path": project.paths.get(definition.root().name, "") if definition else "",
            "line": definition.lineno if definition else 0,
            **extra,
        }

    def touch(name: str, context: str, lifetime: str) -> None:
        lifetimes.setdefault(name, {}).setdefault(context, lifetime)

    contexts: dict[str, dict] = {}
    for entry in execution.entries:
        # Requests share one context per route (middleware, guards, handler);
        # startup, lifespan and worker code runs in a context named after
        # its entry function.
        key = entry.context if entry.lifetime == "request" else entry.symbol
        context = contexts.setdefault(
            key,
            {
                "id": key,
                "label": "",
                "lifetime": entry.lifetime,
                "entries": [],
            },
        )
        context["entries"].append(
            {
                "symbol": entry.symbol,
                "phase": entry.phase,
                "guarantees": list(entry.guarantees),
            }
        )
        if (
            entry.phase in {"handler", "startup", "lifespan", "worker"}
            or not context["label"]
        ):
            context["label"] = context_label(entry)
            context["path"] = entry.path
        node(entry.symbol, kind="entry", phase=entry.phase)
        touch(entry.symbol, key, entry.lifetime)

    for edge in execution.edges:
        if edge.kind not in RUNS or not edge.target:  # unnamed dynamic targets
            continue
        source = qualified(edge.source.path, edge.source.symbol)
        if not source:
            continue
        node(source)
        node(edge.target)
        touch(source, edge.context, edge.lifetime)
        touch(edge.target, edge.context, edge.lifetime)
        key = (source, edge.target, edge.kind)
        record = edges.setdefault(
            key,
            {
                "source": source,
                "target": edge.target,
                "kind": edge.kind,
                "contexts": [],
            },
        )
        if edge.context not in record["contexts"]:
            record["contexts"].append(edge.context)
        if edge.context not in contexts:
            contexts[edge.context] = {
                "id": edge.context,
                "label": "Module import"
                if edge.phase == "import"
                else f"Unbound · {short(edge.context)}",
                "lifetime": edge.lifetime,
                "entries": [],
            }

    for event in execution.events:
        if event.kind not in DRAWN_EVENTS:
            continue
        source = qualified(event.source.path, event.source.symbol)
        if not source:
            continue
        name = (
            f"event:{event.kind}:{event.source.path}:{event.source.line}:{event.target}"
        )
        node(source)
        nodes.setdefault(
            name,
            {
                "id": name,
                "label": f"{event.kind}: {short(event.target)}",
                "kind": "event",
                "event": str(event.kind),
                "target": event.target,
                "path": event.source.path,
                "line": event.source.line,
                "trace": list(event.trace),
                "detail": event.detail,
            },
        )
        touch(source, event.context, event.lifetime)
        touch(name, event.context, event.lifetime)
        record = edges.setdefault(
            (source, name, "event"),
            {"source": source, "target": name, "kind": "event", "contexts": []},
        )
        if event.context not in record["contexts"]:
            record["contexts"].append(event.context)

    reported = []
    for finding in findings:
        target = qualified(finding.path, finding.symbol)
        reported.append(
            {
                "rule": finding.rule,
                "severity": finding.severity,
                "root_cause": finding.root_cause,
                "path": finding.path,
                "line": finding.line,
                "symbol": finding.symbol,
                "message": finding.message,
                "evidence": list(finding.evidence),
                "suggestion": finding.suggestion,
                "node": target if target in nodes else "",
                "module": project.module_of.get(finding.path, ""),
            }
        )

    return {
        "meta": {
            "root": project.root.name,
            "generated": datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
            "complete": execution.summary()["complete"],
            "unresolved": len(execution.summary()["unresolved"]),
        },
        "contexts": sorted(contexts.values(), key=context_order),
        "execution": {
            "nodes": list(nodes.values()),
            "edges": list(edges.values()),
            "lifetimes": lifetimes,
        },
        "modules": modules(project, graphs),
        "findings": reported,
    }


def modules(project, graphs: Graphs) -> dict:
    cyclic = {m for m in graphs.import_components if graphs.module_cycle(m)}
    feature_cycles = {
        feature
        for component in nx.strongly_connected_components(graphs.features)
        if len(component) > 1
        for feature in component
    }
    groups = {}
    nodes = []
    for module in sorted(project.modules):
        group = a.feature_of(module) or ".".join(module.split(".")[:2])
        groups.setdefault(group, {"id": group, "label": short_group(group)})
        nodes.append(
            {
                "id": module,
                "label": module.removeprefix("app."),
                "layer": layer(module),
                "group": group,
                "path": project.paths[module],
                "cycle": module in cyclic,
            }
        )
    edges = [
        {
            "source": importer,
            "target": imported,
            "cycle": (importer in cyclic and imported in graphs.module_cycle(importer))
            or (
                a.feature_of(importer) in feature_cycles
                and a.feature_of(imported) in feature_cycles
                and a.feature_of(importer) != a.feature_of(imported)
            ),
        }
        for importer, imported in sorted(graphs.imports.edges)
    ]
    return {"groups": list(groups.values()), "nodes": nodes, "edges": edges}


def render(data: dict) -> str:
    template = files("flowcheck").joinpath("visual.html").read_text(encoding="utf-8")
    # Embedded as JSON in a script tag: escape "</" so data cannot end the tag.
    payload = json.dumps(data, separators=(",", ":")).replace("</", "<\\/")
    return template.replace("/*__DATA__*/{}", payload, 1)


LAYERS = (
    "core",
    "api",
    "features",
    "integrations",
    "models",
    "database",
    "capabilities",
    "workers",
)


def layer(module: str) -> str:
    parts = module.split(".")
    return parts[1] if len(parts) > 1 and parts[1] in LAYERS else "other"


def short(name: str) -> str:
    parts = name.split(".")
    return ".".join(parts[-2:]) if len(parts) > 2 else name


def short_group(group: str) -> str:
    return group.removeprefix("app.").replace("features.", "features/") or "app"


def context_label(entry) -> str:
    if entry.lifetime == "request":
        method = entry.context.split(":")[1].upper() if ":" in entry.context else ""
        return f"{method} {entry.path}".strip()
    return f"{entry.phase.capitalize()} · {short(entry.symbol)}"


def context_order(context: dict) -> tuple:
    rank = {"application": 0, "request": 1, "job": 2}.get(context["lifetime"], 3)
    return rank, context["label"]
