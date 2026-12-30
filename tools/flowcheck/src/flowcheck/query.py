"""``flowcheck query``: precise answers about the code, for people and agents.

Every answer names things the same way: an *entity* is a module, class,
function or method, identified by its qualified name and located by
``file:line-end``; a *relation* joins two entities and is located where it
happens (the call site, the import line, the base-class expression).

Relations
    calls       a call, await, dependency binding or injection that runs the
                target (from the semantic execution model and value provenance)
    references  the target is named without being called: a handler listed in
                a router, a callback passed as a value, a class used in a type
    imports     a runtime import between app modules
    inherits    a class's base
    framework   the framework or Python runs the target without a visible call
                (a dunder method, an override of a library hook)

Targets (``TARGET``) are written as
    app.api.errors.log_exception    a qualified name
    log_exception                   a short name, or Class.method
    app/api/errors.py               a file (its module)
    app/api/errors.py:104           the innermost function or class at a line

A short name matching several entities is an error listing them, so an answer
never silently picks one.
"""

import argparse
import difflib
import json
import re
import sys
from collections import deque
from dataclasses import asdict, dataclass
from functools import cached_property
from itertools import pairwise
from pathlib import Path
from textwrap import dedent
from typing import Any

import networkx as nx
from astroid import nodes

from flowcheck import architecture as a
from flowcheck import behaviour, dimensions, explain, structure
from flowcheck.checks import declared
from flowcheck.constraints import select
from flowcheck.graphs import RUNS, Graphs
from flowcheck.project import Project, analysis_root
from flowcheck.syntax import FUNCTION

RELATIONS = ("calls", "references", "imports", "inherits", "framework")
VERBS = {"call": "calls", "await": "awaits", "binding": "binds", "injection": "injects"}


class QueryError(Exception):
    """A question that cannot be answered as asked (exit code 2)."""


@dataclass(frozen=True)
class Entity:
    id: str
    kind: str  # module, class, function, method
    file: str
    line: int
    end_line: int

    @property
    def at(self) -> str:
        return f"{self.file}:{self.line}" + (f"-{self.end_line}" if self.end_line != self.line else "")

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class Relation:
    relation: str  # one of RELATIONS
    source: str
    target: str
    file: str
    line: int
    detail: str = ""  # calls: call/await/binding/injection; framework: why

    def to_dict(self) -> dict:
        return {key: value for key, value in asdict(self).items() if value != ""}


class Index:
    def __init__(self, root: Path):
        self.root = root

    @cached_property
    def project(self) -> Project:
        # Built on first use: questions answered from source alone stay fast.
        return Project(self.root)

    def close(self) -> None:
        if "project" in self.__dict__:
            self.project.close()

    @cached_property
    def graphs(self) -> Graphs:
        return Graphs(self.project, self.project.execution())

    # Entities -------------------------------------------------------------------

    @cached_property
    def entities(self) -> dict[str, Entity]:
        project = self.project
        found = {}
        for module, path in project.paths.items():
            lines = len(project.sources[module].splitlines()) or 1
            found[module] = Entity(module, "module", path, 1, lines)
        for name, cls in project.classes.items():
            found[name] = self.entity(name, "class", cls)
        for name, function in project.functions.items():
            kind = "method" if isinstance(function.parent, nodes.ClassDef) else "function"
            found[name] = self.entity(name, kind, function)
        return found

    def entity(self, name: str, kind: str, node) -> Entity:
        path = self.project.paths[node.root().name]
        return Entity(name, kind, path, node.lineno or 0, node.tolineno or node.lineno or 0)

    def node(self, entity: Entity):
        if entity.kind == "module":
            return self.project.modules[entity.id]
        if entity.kind == "class":
            return self.project.classes[entity.id]
        return self.project.functions[entity.id]

    def resolve(self, target: str) -> Entity:
        found = self.candidates(target)
        if len(found) == 1:
            return found[0]
        if not found:
            close = difflib.get_close_matches(target, [*self.entities, *(e.id.rsplit(".", 1)[-1] for e in self.entities.values())], n=5)
            hint = f"; did you mean {', '.join(dict.fromkeys(close))}?" if close else ""
            raise QueryError(f"nothing named {target!r}{hint}")
        listing = "\n".join(f"  {e.kind:<8} {e.id}  ({e.at})" for e in found[:15])
        raise QueryError(f"{target!r} matches {len(found)} entities; use a qualified name:\n{listing}")

    def candidates(self, target: str) -> list[Entity]:
        entities = self.entities
        path, _, line = target.rpartition(":") if target.rpartition(":")[2].isdigit() else (target, "", "")
        if Path(path).is_absolute():
            try:
                path = Path(path).resolve().relative_to(self.root).as_posix()
            except ValueError:
                raise QueryError(f"{path} is outside the backend") from None
        path = path.removeprefix("backend/")
        if path.endswith(".py"):
            module = self.project.module_of.get(path)
            if module is None:
                raise QueryError(f"{path} is not a file of the application")
            if not line:
                return [entities[module]]
            if not line.isdigit():
                raise QueryError(f"{target!r}: expected FILE:LINE")
            number = int(line)
            inside = [e for e in entities.values() if e.file == path and e.kind != "module" and e.line <= number <= e.end_line]
            return [min(inside, key=lambda e: e.end_line - e.line)] if inside else [entities[module]]
        if target in entities:
            return [entities[target]]
        suffix = f".{target}"
        return sorted((e for e in entities.values() if e.id.endswith(suffix)), key=lambda e: e.id)

    def within(self, entity: Entity) -> set[str]:
        """The entity and everything defined inside it."""
        if entity.kind == "module":
            return {e.id for e in self.entities.values() if e.file == entity.file}
        return {e.id for e in self.entities.values() if e.id == entity.id or e.id.startswith(f"{entity.id}.")}

    # Relations ------------------------------------------------------------------

    @cached_property
    def relations(self) -> list[Relation]:
        project, graphs = self.project, self.graphs
        entities = self.entities
        found: dict[tuple, Relation] = {}

        def add(relation: Relation):
            if relation.source in entities and relation.target in entities and relation.source != relation.target:
                found.setdefault((relation.relation, relation.source, relation.target, relation.line), relation)

        for edge in graphs.execution.edges:
            module = project.module_of.get(edge.source.path)
            if module and edge.kind in RUNS:
                add(Relation("calls", f"{module}.{edge.source.symbol}", edge.target, edge.source.path, edge.source.line, edge.kind))
        flows = graphs.flows
        for function in project.functions:
            for point in flows.within(function, "call"):
                if point.name in project.functions:
                    add(Relation("calls", function, point.name, point.path, point.line, "call"))
        called = {(r.source, r.target) for r in found.values()}
        for module, tree in project.modules.items():
            for item in tree.nodes_of_class((nodes.Name, nodes.Attribute)):
                if isinstance(item.parent, nodes.Call) and item.parent.func is item:
                    continue
                target = project.resolve(item)
                if target not in project.functions and target not in project.classes:
                    continue
                source = owner(item, module)
                if (source, target) not in called:
                    add(Relation("references", source, target, project.paths[module], item.lineno or 0))
        for importer, imported in graphs.imports.edges:
            details = project.graph.get_import_details(importer=importer, imported=imported)
            line = min((detail["line_number"] for detail in details), default=0)
            add(Relation("imports", importer, imported, project.paths[importer], line))
        for name, cls in project.classes.items():
            for base in cls.bases:
                add(Relation("inherits", name, project.resolve(base), project.paths[cls.root().name], base.lineno or 0))
        for name, function in project.functions.items():
            if reason := graphs.framework_owned(function):
                source = owner(function, function.root().name)
                add(Relation("framework", source, name, project.paths[function.root().name], function.lineno or 0, reason))
        return sorted(found.values(), key=lambda r: (r.file, r.line, r.relation, r.target))

    @cached_property
    def outgoing(self) -> dict[str, list[Relation]]:
        grouped: dict[str, list[Relation]] = {}
        for relation in self.relations:
            grouped.setdefault(relation.source, []).append(relation)
        return grouped

    @cached_property
    def incoming(self) -> dict[str, list[Relation]]:
        grouped: dict[str, list[Relation]] = {}
        for relation in self.relations:
            grouped.setdefault(relation.target, []).append(relation)
        return grouped

    def graph(self, kinds) -> nx.MultiDiGraph:
        graph = nx.MultiDiGraph()
        for relation in self.relations:
            if relation.relation in kinds:
                graph.add_edge(relation.source, relation.target, relation=relation)
        return graph


def owner(node, module: str) -> str:
    """The function or class a node sits in, else its module."""
    scope = node.parent if isinstance(node, (*FUNCTION, nodes.ClassDef)) else node
    while scope is not None:
        if isinstance(scope, (*FUNCTION, nodes.ClassDef)):
            return scope.qname()
        scope = scope.parent
    return module


def kinds_of(text: str) -> tuple[str, ...]:
    chosen = tuple(item.strip() for item in text.split(",") if item.strip())
    if unknown := set(chosen) - set(RELATIONS):
        raise QueryError(f"unknown relations {sorted(unknown)}; choose from {', '.join(RELATIONS)}")
    return chosen


# Questions ------------------------------------------------------------------------
# Each returns (data for --json, lines of text).


def locate(index: Index, args) -> tuple[dict, list[str]]:
    found = index.candidates(args.target) if not args.target.endswith(".py") else [index.resolve(args.target)]
    if not found:
        index.resolve(args.target)  # raises with suggestions
    rows, text = [], []
    for entity in found[: args.limit]:
        node = index.node(entity)
        signature = signature_of(node) if entity.kind in {"function", "method", "class"} else ""
        doc = (node.doc_node.value.strip().splitlines() or [""])[0] if getattr(node, "doc_node", None) else ""
        parent = entity.id.rsplit(".", 1)[0]
        rows.append(entity.to_dict() | {"signature": signature, "doc": doc, "parent": parent})
        text += [f"{entity.kind:<8} {entity.id}", f"  at        {entity.at}"]
        if signature:
            text.append(f"  signature {signature}")
        text.append(f"  in        {parent}")
        if doc:
            text.append(f"  doc       {doc}")
    return {"matches": rows, "truncated": len(found) > args.limit}, text + more(len(found), args.limit)


def signature_of(node) -> str:
    if isinstance(node, nodes.ClassDef):
        bases = ", ".join(base.as_string() for base in node.bases)
        return f"class {node.name}({bases})" if bases else f"class {node.name}"
    prefix = "async " if isinstance(node, nodes.AsyncFunctionDef) else ""
    returns = f" -> {node.returns.as_string()}" if node.returns else ""
    return f"{prefix}def {node.name}({node.args.as_string()}){returns}"


def outline(index: Index, args) -> tuple[dict, list[str]]:
    entity = index.resolve(args.target)
    if entity.kind != "module":
        raise QueryError(f"outline takes a file; {args.target!r} is a {entity.kind}")
    inside = sorted((e for e in index.entities.values() if e.file == entity.file and e.kind != "module"), key=lambda e: (e.line, e.id))
    module = entity.id
    text = [f"{entity.file}  ({entity.end_line} lines)", f"  role {a.role(entity.file) or '-'}   domain {a.domain(entity.file)}", ""]
    for item in inside:
        depth = item.id.removeprefix(f"{module}.").count(".")
        text.append(f"{'  ' * (depth + 1)}{item.kind:<8} {item.id.rsplit('.', 1)[-1]:<32} {item.line}-{item.end_line}")
    data = {
        "file": entity.file,
        "module": module,
        "role": a.role(entity.file),
        "domain": a.domain(entity.file),
        "entities": [e.to_dict() for e in inside],
    }
    return data, text


def neighbours(index: Index, args, direction: str) -> tuple[dict, list[str]]:
    entity = index.resolve(args.target)
    kinds = kinds_of(args.relations)
    edges = index.incoming if direction == "in" else index.outgoing
    seeds = index.within(entity)
    rows: list[dict] = []
    text = [f"{'Callers of' if direction == 'in' else 'Called from'} {entity.id} ({entity.at})"]
    seen = set(seeds)
    frontier = deque((seed, 1) for seed in sorted(seeds))
    while frontier and len(rows) < args.limit:
        current, depth = frontier.popleft()
        for relation in edges.get(current, []):
            if relation.relation not in kinds:
                continue
            other = relation.source if direction == "in" else relation.target
            if direction == "out" and other in seeds or direction == "in" and other in seeds:
                continue
            target = index.entities[other]
            rows.append({"depth": depth, "entity": target.to_dict(), "via": relation.to_dict()})
            label = relation.detail if relation.relation == "calls" else relation.relation
            text.append(f"{'  ' * depth}{other}  {target.at}  [{label} at {relation.file}:{relation.line}]")
            if other not in seen and depth < args.depth:
                seen.add(other)
                frontier.append((other, depth + 1))
            if len(rows) >= args.limit:
                break
    if len(text) == 1:
        text.append("  (none)")
    return {"target": entity.to_dict(), "direction": direction, "results": rows, "truncated": len(rows) >= args.limit}, text


def callers(index, args):
    return neighbours(index, args, "in")


def callees(index, args):
    return neighbours(index, args, "out")


def imports(index: Index, args) -> tuple[dict, list[str]]:
    entity = module_entity(index, args.target)
    from flowcheck import locality  # noqa: PLC0415 - keeps startup light for other questions

    project = index.project
    found = [item for item in locality.imports(project, index.graphs.imports) if item.importer == entity.file]
    lines = {r.target: r.line for r in index.outgoing.get(entity.id, []) if r.relation == "imports"}
    external = sorted({name.split(".")[0] for name in project.graph.find_modules_directly_imported_by(entity.id) if name not in project.modules})
    rows = [
        {
            "file": item.imported,
            "module": project.module_of[item.imported],
            "line": lines.get(project.module_of[item.imported], 0),
            "distance": item.distance,
            "cross_domain": item.cross_domain,
        }
        for item in sorted(found, key=lambda item: item.imported)
    ]
    text = [f"{entity.file} imports {len(rows)} app files"]
    text += [f"  {row['file']:<52} line {row['line']:<4} distance {row['distance']}{'  cross-domain' if row['cross_domain'] else ''}" for row in rows]
    standard = [name for name in external if name in sys.stdlib_module_names]
    third_party = [name for name in external if name not in sys.stdlib_module_names]
    text.append(f"  third-party: {', '.join(third_party) or '-'}")
    text.append(f"  standard library: {', '.join(standard) or '-'}")
    return {"file": entity.file, "imports": rows, "third_party": third_party, "standard_library": standard}, text


def consumers(index: Index, args) -> tuple[dict, list[str]]:
    entity = module_entity(index, args.target)
    rows = [
        {"file": index.entities[r.source].file, "module": r.source, "line": r.line}
        for r in sorted(index.incoming.get(entity.id, []), key=lambda r: r.source)
        if r.relation == "imports"
    ]
    text = [f"{entity.file} is imported by {len(rows)} app files"] + [f"  {row['file']}:{row['line']}" for row in rows]
    return {"file": entity.file, "consumers": rows}, text


def module_entity(index: Index, target: str) -> Entity:
    entity = index.resolve(target)
    if entity.kind != "module":
        entity = index.entities[index.project.module_of[entity.file]]
    return entity


def path(index: Index, args) -> tuple[dict, list[str]]:
    source, target = index.resolve(args.source), index.resolve(args.target)
    graph = index.graph(kinds_of(args.relations))
    try:
        chain = nx.shortest_path(graph, source.id, target.id)
    except nx.NetworkXNoPath, nx.NodeNotFound:
        return {"source": source.to_dict(), "target": target.to_dict(), "path": None}, [f"No {args.relations} path from {source.id} to {target.id}"]
    steps, text = [], [f"{source.id} reaches {target.id} in {len(chain) - 1} steps"]
    for first, second in pairwise(chain):
        relation = min((data["relation"] for data in graph.get_edge_data(first, second).values()), key=lambda r: (r.file, r.line))
        steps.append(relation.to_dict())
        label = relation.detail if relation.relation == "calls" else relation.relation
        text.append(f"  {first} -{label}-> {second}   at {relation.file}:{relation.line}")
    return {"source": source.to_dict(), "target": target.to_dict(), "path": steps}, text


def subgraph(index: Index, args) -> tuple[dict, list[str]]:
    entity = index.resolve(args.target)
    kinds = kinds_of(args.relations)
    seeds = index.within(entity) if args.include_inner else {entity.id}
    nodes_found, edges = set(seeds), []
    frontier = deque((seed, 0) for seed in sorted(seeds))
    while frontier:
        current, depth = frontier.popleft()
        if depth >= args.depth:
            continue
        candidates = []
        if args.direction in {"out", "both"}:
            candidates += [(r, r.target) for r in index.outgoing.get(current, [])]
        if args.direction in {"in", "both"}:
            candidates += [(r, r.source) for r in index.incoming.get(current, [])]
        for relation, other in candidates:
            if relation.relation not in kinds:
                continue
            edges.append(relation)
            if other not in nodes_found:
                nodes_found.add(other)
                frontier.append((other, depth + 1))
    edges = list(dict.fromkeys(edges))
    truncated = len(nodes_found) > args.limit
    kept = sorted(nodes_found, key=lambda name: (name not in seeds, name))[: args.limit]
    edges = [r for r in edges if r.source in kept and r.target in kept]
    entities = [index.entities[name] for name in kept]
    data = {"seed": entity.to_dict(), "nodes": [e.to_dict() for e in entities], "edges": [r.to_dict() for r in edges], "truncated": truncated}
    if args.mermaid:
        ids = {name: f"n{number}" for number, name in enumerate(kept)}
        text = ["flowchart LR"] + [f'  {ids[e.id]}["{e.id.rsplit(".", 1)[-1]}<br/>{e.at}"]' for e in entities]
        text += [f"  {ids[r.source]} -->|{r.detail or r.relation}| {ids[r.target]}" for r in edges]
        return data, text
    text = [
        f"Graph around {entity.id}: {len(entities)} entities, {len(edges)} relations ({', '.join(kinds)}; depth {args.depth}, {args.direction})",
        "",
        "Entities",
    ]
    text += [f"  {e.kind:<8} {e.id}  {e.at}" for e in entities]
    text += ["", "Relations"]
    text += [f"  {r.source} -{r.detail or r.relation}-> {r.target}  at {r.file}:{r.line}" for r in edges]
    if truncated:
        text.append(f"\n(truncated to {args.limit} entities; raise --limit or lower --depth)")
    return data, text


def flow(index: Index, args) -> tuple[dict, list[str]]:
    from flowcheck.cli import explain as provenance  # noqa: PLC0415 - shares flowcheck flow

    data = provenance(index.project.root, args.location)
    text = []
    for item in data.get("points", []):
        text.append(item["point"])
        for key in ("origins", "affects", "decided_by"):
            if item.get(key):
                text.append(f"  {key.replace('_', ' ')}:")
                text += [f"    {entry}" for entry in item[key][: args.limit]]
    return data, text or [json.dumps(data, indent=2)]


def inputs(index: Index, args) -> tuple[dict, list[str]]:
    entity = index.resolve(args.target)
    if entity.kind not in {"function", "method"}:
        raise QueryError(f"inputs takes a function; {args.target!r} is a {entity.kind}")
    points = index.graphs.flows.inputs(entity.id)
    rows = [{"kind": p.kind, "of": p.symbol, "name": p.name, "file": p.path, "line": p.line} for p in points]
    text = [f"{entity.id}'s result depends on {len(rows)} values from outside its body:", f"  {explain.describe_inputs(points)}", ""]
    for row in rows:
        name = row["name"] if row["kind"] == "parameter" else f"{row['of']}.{row['name']}" if row["name"] else row["of"]
        where = f"{row['file']}:{row['line']}" if row["file"] else "(outside the app)"
        text.append(f"  {row['kind']:<9} {name}  {where}")
    return {"target": entity.to_dict(), "inputs": rows}, text


def behaviours(index: Index, args) -> tuple[dict, list[str]]:
    from flowcheck import hotspots  # noqa: PLC0415 - heavy; only this question needs it
    from flowcheck.failures import Pipeline  # noqa: PLC0415

    project, graphs = index.project, index.graphs
    pipeline = Pipeline(project, graphs.flows)
    found = behaviour.behaviours(project, graphs, pipeline)
    if not args.name:
        text = [f"{len(found)} behaviours (pass one as NAME for details)"]
        text += [f"  {item.name:<60} entry {', '.join(r.rsplit('.', 1)[-1] for r in item.roots)}" for item in found]
        return {"behaviours": [{"name": item.name, "entry_points": list(item.roots)} for item in found]}, text
    matches = [item for item in found if args.name.lower() in item.name.lower()]
    # A name that is exactly one behaviour's is that behaviour, even when it is part of others.
    matches = [item for item in matches if item.name.lower() == args.name.lower()] or matches
    if len(matches) != 1:
        names = "\n".join(f"  {item.name}" for item in (matches or found))
        raise QueryError(f"{args.name!r} matches {len(matches)} behaviours:\n{names}")
    item = matches[0]
    runs = behaviour.runs(graphs)
    functions = set(item.roots)
    for root in item.roots:
        functions |= set(nx.descendants(runs, root))
    entities = sorted((index.entities[name] for name in functions), key=lambda e: (e.file, e.line))
    data: dict[str, Any] = {
        "name": item.name,
        "entry_points": [index.entities[r].to_dict() for r in item.roots],
        "runs": [e.to_dict() for e in entities],
    }
    text = [item.name, "  entry points:"] + [f"    {index.entities[r].id}  {index.entities[r].at}" for r in item.roots]
    files = len({e.file for e in entities})
    text += [f"  runs {plural(len(entities), 'function')} in {plural(files, 'file')}:"] + [f"    {e.id}  {e.at}" for e in entities[: args.limit]]
    text += more(len(entities), args.limit, "    ")
    if item.name.startswith("failure:"):
        table = hotspots.table(project, graphs)
        row = table["behaviours"].get(item.name, {})
        data["decisions"] = row.get("decisions_detail", [])
        data["setup"] = row.get("setup_detail", [])
        text += [f"  {row.get('decided', '').rsplit('.', 1)[-1]}'s class is decided {len(data['decisions'])} times:"] + [
            f"    {d}" for d in data["decisions"]
        ]
        text += ["  wired up by:"] + [f"    {s}" for s in data["setup"]]
    return data, text


def metrics(index: Index, args) -> tuple[dict, list[str]]:
    from flowcheck import hotspots  # noqa: PLC0415 - heavy; only this question needs it

    entity = index.resolve(args.target)
    table = hotspots.table(index.project, index.graphs)
    unit = {"module": "files", "class": "classes"}.get(entity.kind, "functions")
    key = entity.file if unit == "files" else entity.id
    row = table[unit][key]
    limits = table["limits"][unit]
    text = [f"{entity.id}  {entity.at}"]
    for name, value in row["metrics"].items():
        mark = "over" if name in row["over"] else "near" if name in row["near"] else ""
        detail = row.get("explanations", {}).get(name, "")
        budget = f"limit {limits[name]:<5}" if name in limits else "informational"
        text.append(f"  {name:<14} {value:>6}  {budget} {mark:<5} {detail}".rstrip())
    data: dict[str, Any] = {
        "target": entity.to_dict(),
        "metrics": row["metrics"],
        "limits": limits,
        "over": row["over"],
        "near": row["near"],
        "explanations": row.get("explanations", {}),
        **{key: row[key] for key in ("signals", "severe", "actionable", "hotspot")},
    }
    if row["over"]:
        text.append("  assessment: " + ("hotspot" if row["hotspot"] else "actionable excess" if row["actionable"] else "advisory excess"))
    if unit == "functions":
        contribution = row["contribution"]
        data["contribution"] = contribution
        text.append(
            f"  contribution: {contribution['body_tokens']} syntax tokens, {contribution['body_size']} characters (informational), {contribution['steps']} steps, "
            f"{len(contribution['callers'])} uses; helper reading cost {contribution['delegation_cost']:.2f}"
        )
        found = dimensions.profile(entity.id, index.node(entity))
        data["dimensions"] = found.vector()
        data["dimension_detail"] = {k: v for k, v in found.detail.items() if v}
        text += ["", "  dimensions:"]
        for dimension, values in found.vector().items():
            text.append(f"    {dimension:<16} " + "  ".join(f"{name} {value}" for name, value in values.items()))
        region = structure.region(index.node(entity))
        if region:
            data["region"] = region.to_dict()
            text.append(f"  most concentrated: lines {region.start}-{region.end} ({round(region.share * 100)}% of the weight)")
    return data, text


def findings(index: Index, args) -> tuple[dict, list[str]]:
    from flowcheck import rules  # noqa: PLC0415 - runs the whole analysis

    entity = index.resolve(args.target)
    found = [
        f
        for f in rules.analyse(index.project)
        if f.path == entity.file
        and (entity.kind == "module" or entity.line <= f.line <= entity.end_line)
        and (not args.rule or f.rule.startswith(args.rule))
    ]
    rows = [f.to_dict() for f in found]
    text = [f"{len(rows)} findings in {entity.id} ({entity.at})"]
    for f in found:
        text.append(f"  {f.path}:{f.line} {f.severity} {f.rule} {f.message}")
        text += [f"    evidence: {e}" for e in f.evidence]
    return {"target": entity.to_dict(), "findings": rows}, text


def constraints_for(index: Index, args) -> tuple[dict, list[str]]:
    entity = module_entity(index, args.target)
    paths = list(index.project.paths.values())
    applied = []
    for spec in declared.DECLARED:
        for item in spec.constraints:
            if entity.file not in select(item, paths).captures:
                continue
            terms = {
                key: list(value) if isinstance(value, tuple) else value
                for key, value in vars(item).items()
                if key not in {"target", "exclude", "message", "suggestion", "group_by"} and value not in (None, (), False, "")
            }
            applied.append(Applied(spec.id, spec.severity, item.message or spec.message, terms))
    text = [
        f"{entity.file}",
        f"  role {a.role(entity.file) or '-'}   domain {a.domain(entity.file)}",
        f"  {len(applied)} declared constraints apply:",
    ]
    for item in applied:
        text.append(f"  {item.rule} ({item.severity}): {item.says}")
        text += [f"    {key}: {value}" for key, value in item.terms.items()]
    rows = [asdict(item) for item in applied]
    return {"file": entity.file, "role": a.role(entity.file), "domain": a.domain(entity.file), "constraints": rows}, text


@dataclass(frozen=True)
class Applied:
    rule: str
    severity: str
    says: str
    terms: dict


def plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def operations_of(index: Index, args) -> tuple[dict, list[str]]:
    entity = index.resolve(args.target)
    model = index.project.facts.operations
    names = sorted(name for name in index.within(entity) if name in model.by_function or name == entity.id)
    if entity.kind == "module":
        names = [entity.id, *names]
    rows, text = [], []
    wanted = set(args.kind.split(",")) if args.kind else None
    for name in dict.fromkeys(names):
        found = [item for item in model.of(name) if wanted is None or item.kind in wanted]
        if not found:
            continue
        text.append(f"{name}")
        for item in found:
            rows.append(
                {"function": name, "kind": item.kind, "resource": item.resource, "target": item.target, "line": item.line, "code": item.describe()}
            )
            text.append(f"  line {item.line:<4} {item.describe()[:110]}")
    return {"target": entity.to_dict(), "operations": rows}, text or [f"No operations in {entity.id}"]


def control_flow(index: Index, args) -> tuple[dict, list[str]]:
    entity = index.resolve(args.target)
    if entity.kind not in {"function", "method"}:
        raise QueryError(f"cfg takes a function; {args.target!r} is a {entity.kind}")
    graph = index.project.facts.cfg(index.node(entity))
    ids = {node: f"n{number}" for number, node in enumerate(graph.graph)}
    edges = [{"from": graph.label(a), "to": graph.label(b), "kinds": sorted(graph.graph.edges[a, b]["kinds"])} for a, b in graph.graph.edges]
    data = {"target": entity.to_dict(), "nodes": [graph.label(node) for node in graph.graph], "edges": edges}
    if args.mermaid:
        text = ["flowchart TD"] + [f'  {ids[node]}["{graph.label(node).replace(chr(34), chr(39))}"]' for node in graph.graph]
        text += [f"  {ids[a]} -->|{graph.kind(a, b)}| {ids[b]}" for a, b in graph.graph.edges]
        return data, text
    text = [f"Control flow of {entity.id} ({entity.at}): {len(graph.statements())} statements"]
    for node in sorted(graph.graph, key=lambda n: (n != "ENTRY", n in ("EXIT", "RAISE"), getattr(n, "lineno", 0) or 0)):
        successors = [f"{graph.label(target)} [{graph.kind(node, target)}]" for target in graph.graph.successors(node)]
        if successors:
            text.append(f"  {graph.label(node)}")
            text += [f"    -> {item}" for item in successors]
    return data, text


def system_model(index: Index, args) -> tuple[dict, list[str]]:
    model = index.project.facts.system
    declared = model.declared
    target = args.name or ""
    if target in declared.identities:
        identity = declared.identities[target]
        uses = model.uses_of(target)
        text = [f"{target}: {identity.entity} ({identity.classification}); allowed stores: {', '.join(identity.stores) or 'any'}"]
        for label, items in uses.items():
            text.append(f"  {label}: {', '.join(items) or '-'}")
        return {
            "identity": {"name": target, "entity": identity.entity, "classification": identity.classification, "stores": list(identity.stores)},
            **uses,
        }, text
    tables = [table for table in model.tables.values() if table.name == target or table.model.endswith(f".{target}")]
    if tables:
        table = tables[0]
        users = {
            key: sorted(effect for effect in model.effects(endpoint) if effect.endswith(f":{table.name}"))
            for key, endpoint in model.endpoints.items()
        }
        users = {key: effects for key, effects in users.items() if effects}
        text = [f"{table.store}.{table.name} ({table.model})"]
        text += [f"  {column.name}: {column.identity or '-'}" for column in table.columns]
        text.append(f"  used by: {'; '.join(f'{key} ({", ".join(effects)})' for key, effects in users.items()) or '-'}")
        return {
            "table": {"name": table.name, "model": table.model, "store": table.store, "columns": [vars(c) for c in table.columns]},
            "used_by": users,
        }, text
    endpoints = [endpoint for key, endpoint in model.endpoints.items() if target and target.lower() in key.lower()]
    if target and len(endpoints) == 1:
        endpoint = endpoints[0]
        contract = declared.contracts.get(endpoint.key)
        established = model.established(endpoint)
        effects = model.effects(endpoint)
        data = {
            "endpoint": endpoint.key,
            "handler": endpoint.handler,
            "runs_first": list(endpoint.entries),
            "consumes": [vars(item) for item in endpoint.parameters],
            "effects": sorted(effects),
            "exposes": [{"path": path, "identity": item.identity, "schema": schema} for path, item, schema in model.exposure(endpoint)],
            "established": established,
            "contract": vars(contract) if contract else None,
        }
        text = [endpoint.key, f"  handler: {endpoint.handler}", f"  runs first: {', '.join(endpoint.entries) or '-'}"]
        text.append(f"  consumes: {', '.join(f'{item.name} ({item.identity or "-"})' for item in endpoint.parameters) or '-'}")
        text.append(f"  effects: {', '.join(sorted(effects)) or '-'}")
        text.append(f"  exposes: {', '.join(f'{path} ({item.identity or "-"})' for path, item, _ in model.exposure(endpoint)) or '-'}")
        text.append(f"  established: {'; '.join(f'{name}: {how}' for name, how in established.items()) or '-'}")
        if contract:
            text.append(
                f"  contract: requires {', '.join(contract.requires) or '-'}; effects {', '.join(contract.effects) or '-'}; produces {', '.join(contract.produces) or '-'}"
            )
        else:
            text.append("  contract: none (FF-R3-013)")
        return data, text
    if target:
        raise QueryError(f"{target!r} is no identity, table or single endpoint; try `flowcheck query system` for the overview")
    text = ["Endpoints"] + [
        f"  {key:<56} {'contract' if key in declared.contracts else 'NO CONTRACT'}  effects: {', '.join(sorted(model.effects(e))) or '-'}"
        for key, e in model.endpoints.items()
    ]
    stores: dict[str, list[str]] = {}
    for table in model.tables.values():
        stores.setdefault(table.store, []).append(table.name)
    text += ["", "Stores"] + [f"  {store}: {', '.join(sorted(names))}" for store, names in sorted(stores.items())]
    text += ["", "Identities"] + [f"  {name:<18} {identity.entity} ({identity.classification})" for name, identity in declared.identities.items()]
    text += ["", "Guarantees"] + [
        f"  {name:<14} {guarantee.lifetime:<11} by {', '.join(guarantee.established_by) or '-'}" for name, guarantee in declared.guarantees.items()
    ]
    data = {
        "endpoints": {key: {"contract": key in declared.contracts, "effects": sorted(model.effects(e))} for key, e in model.endpoints.items()},
        "stores": stores,
        "identities": list(declared.identities),
        "guarantees": list(declared.guarantees),
    }
    return data, text


def source(index: Index, args) -> tuple[dict, list[str]]:
    """The exact source of one function, class or method, decorators
    included, with line numbers: the read without a whole-file dump."""
    entity = index.resolve(args.target)
    if entity.kind == "module":
        raise QueryError(f"{args.target!r} is a file; name a function, class or method in it (`flowcheck query outline {entity.file}` lists them)")
    node = index.node(entity)
    start = node.decorators.fromlineno if getattr(node, "decorators", None) else entity.line
    lines = index.project.sources[index.project.module_of[entity.file]].splitlines()[start - 1 : entity.end_line]
    width = len(str(entity.end_line))
    text = [f"{entity.kind} {entity.id}  {entity.file}:{start}-{entity.end_line}", ""]
    text += [f"{number:>{width}}  {line}" for number, line in enumerate(lines, start)]
    return {"target": entity.to_dict(), "start": start, "source": "\n".join(lines)}, text


TEST_DIRECTORIES = ("tests", "packages")


def tests(index: Index, args) -> tuple[dict, list[str]]:
    """Test files that exercise a symbol or file: they import its module (or
    name it by dotted path, as monkeypatch does) and mention it, with the lines."""
    entity = index.resolve(args.target)
    module = index.project.module_of[entity.file]
    short = entity.id.rsplit(".", 1)[-1] if entity.kind != "module" else ""
    word = re.compile(rf"\b{re.escape(short)}\b") if short else None
    root = index.project.root
    found = []
    for directory in TEST_DIRECTORIES:
        for path in sorted((root / directory).rglob("test_*.py")) if (root / directory).is_dir() else ():
            if any(part in {".venv", "node_modules", "__pycache__"} for part in path.parts):
                continue
            text = path.read_text(errors="ignore")
            refers = module in text or f"from {module.rpartition('.')[0]} import {module.rpartition('.')[2]}" in text
            if not refers:
                continue
            lines = [number for number, line in enumerate(text.splitlines(), 1) if (word.search(line) if word else module in line)]
            if lines:
                found.append({"file": str(path.relative_to(root)), "lines": lines})
    text = [f"Tests mentioning {entity.id} ({entity.at}): {plural(len(found), 'file')}"]
    for item in found[: args.limit]:
        shown = ", ".join(map(str, item["lines"][:12])) + (" ..." if len(item["lines"]) > 12 else "")
        text.append(f"  {item['file']}  lines {shown}")
    return {"target": entity.to_dict(), "tests": found}, text + more(len(found), args.limit)


EFFECT_KINDS = "read,write,acquire,release,global_state,hidden_input"


def effects(index: Index, args) -> tuple[dict, list[str]]:
    """``operations`` narrowed to what changes or reaches beyond the code:
    database and external reads and writes, resources, global and hidden state."""
    args.kind = args.kind or EFFECT_KINDS
    return operations_of(index, args)


def io_paths(index: Index, args) -> tuple[dict, list[str]]:
    from flowcheck.io_paths import Paths, render  # noqa: PLC0415 - only this view needs traversal

    entity = index.resolve(args.target)
    if entity.kind not in {"function", "method"}:
        raise QueryError("io-paths takes a function, method or FILE:LINE")
    summary = Paths(index.project).summary(entity.id)
    summary["symbol"] = entity.id
    return {"target": entity.to_dict(), **summary}, [render(summary), "", summary["scope"]]


def schema(index: Index, args) -> tuple[dict, list[str]]:
    """A table's store and columns with their identities, and the endpoints
    that read or write it (``system`` for one table or model)."""
    model = index.project.facts.system
    if not any(table.name == args.name or table.model.endswith(f".{args.name}") for table in model.tables.values()):
        names = sorted(table.name for table in model.tables.values())
        raise QueryError(f"{args.name!r} is no table or model; tables: {', '.join(names)}")
    return system_model(index, args)


def token_counts(index: Index, args) -> tuple[dict, list[str]]:
    """Semantic tokens (layout, comments and docstrings excluded) in the app,
    a directory, a file or one definition, broken down one level."""
    from flowcheck import tokens  # noqa: PLC0415 - only this question needs it

    root = index.root
    target = (args.target or "app").rstrip("/") or "."
    path, _, line = target.partition(":")
    try:
        if not line and (root / path).is_dir():
            total, rows = tokens.directory(root, Path(path).as_posix(), every_file=args.by_file)
        elif path.endswith(".py"):
            if not (root / path).is_file():
                raise QueryError(f"{path} is not a file under {root}")
            if line and not line.isdigit():
                raise QueryError(f"{target!r}: expected FILE:LINE")
            found = tokens.definition(root, path, int(line)) if line else None
            total, rows = found or tokens.file(root, path)
        else:
            entity = index.resolve(target)
            found = tokens.definition(root, entity.file, entity.line) if entity.kind != "module" else None
            total, rows = found or tokens.file(root, entity.file)
    except ValueError as error:
        raise QueryError(str(error)) from error
    where = f"  {total.files} files" if total.kind == "directory" else f"  lines {total.line}-{total.end_line}" if total.line else ""
    text = [f"{total.kind} {total.name}: {total.tokens} semantic tokens{where}"]
    width = max((len(row.name) for row in rows[: args.limit]), default=0)
    for row in rows[: args.limit]:
        share = f"{row.tokens / total.tokens:6.1%}" if total.tokens else ""
        detail = f"{row.files} files" if row.kind == "directory" else f"lines {row.line}-{row.end_line}" if row.line else ""
        text.append(f"  {row.name:<{width}}  {row.tokens:>7}  {share}  {row.kind:<9} {detail}".rstrip())
    data = {"target": total.to_dict(), "tokens": total.tokens, "breakdown": [row.to_dict() for row in rows]}
    return data, text + more(len(rows), args.limit, "  ")


def more(total: int, limit: int, indent: str = "") -> list[str]:
    return [f"{indent}... {total - limit} more (raise --limit)"] if total > limit else []


# Command line ---------------------------------------------------------------------

TARGETS = dedent("""\
    TARGET is a qualified name (app.api.errors.log_exception), a short name or
    Class.method (log_exception, PermissionGuard.__call__), a file
    (app/api/errors.py), or FILE:LINE for the innermost function at that line.""")

QUESTIONS: dict[str, dict[str, Any]] = {
    "locate": {
        "run": locate,
        "help": "where something is defined: file, lines, signature, docstring",
        "examples": ["locate log_exception", "locate PermissionGuard", "locate app/api/errors.py:104"],
    },
    "outline": {
        "run": outline,
        "help": "a file's classes and functions with their lines, role and domain",
        "examples": ["outline app/api/errors.py"],
    },
    "callers": {
        "run": callers,
        "help": "what calls (or references) a function, class or module, with call-site lines",
        "examples": ["callers response_for", "callers get_grant --depth 3", "callers app/api/errors.py --relations calls,references"],
    },
    "callees": {
        "run": callees,
        "help": "what a function, class or module calls, with call-site lines",
        "examples": ["callees create_app", "callees log_exception --depth 2"],
    },
    "imports": {
        "run": imports,
        "help": "the app files a file imports (line, directory distance, cross-domain) and its external packages",
        "examples": ["imports app/core/app.py"],
    },
    "consumers": {
        "run": consumers,
        "help": "the app files that import a file, with the import line",
        "examples": ["consumers app/models/schema/types.py"],
    },
    "path": {
        "run": path,
        "help": "the shortest chain from SOURCE to TARGET, every step with its line",
        "examples": ["path create_app log_exception", "path app/core/app.py app/core/errors.py --relations imports"],
    },
    "graph": {
        "run": subgraph,
        "help": "the entities and relations around a target (text, JSON or Mermaid)",
        "examples": ["graph log_exception", "graph app/api/errors.py --depth 2 --direction both", "graph create_app --mermaid"],
    },
    "flow": {
        "run": flow,
        "help": "where the values at FILE:LINE come from, what they affect, what decides they run",
        "examples": ["flow app/api/errors.py:107"],
    },
    "inputs": {
        "run": inputs,
        "help": "every value from outside a function that its result depends on",
        "examples": ["inputs get_grant"],
    },
    "operations": {
        "run": operations_of,
        "help": "what each call and meaningful statement does: read, write, validation, acquire, release, dispatch, ...",
        "examples": ["operations PermissionGuard.__call__", "operations app/api/errors.py --kind write,acquire,release"],
    },
    "cfg": {
        "run": control_flow,
        "help": "a function's control-flow graph: every path, including the ones exceptions take",
        "examples": ["cfg check_databases", "cfg PermissionGuard.__call__ --mermaid"],
    },
    "system": {
        "run": system_model,
        "help": "the system model: endpoints, contracts, stores, identities; or one identity's, table's or endpoint's lifecycle",
        "examples": ["system", "system SurveyId", "system surveys", 'system "GET /projects"'],
    },
    "source": {
        "run": source,
        "help": "the exact source of one function, class or method, with line numbers",
        "examples": ["source create_project", "source PermissionGuard.__call__", "source app/features/projects/service.py:15"],
    },
    "tests": {
        "run": tests,
        "help": "the test files that exercise a symbol or file, with the lines that mention it",
        "examples": ["tests get_grant", "tests app/features/projects/service.py"],
    },
    "io-paths": {
        "run": io_paths,
        "help": "bounded external-operation paths through a function and its application helpers",
        "examples": ["io-paths app.features.surveys.routes.get_survey"],
    },
    "effects": {
        "run": effects,
        "help": "what a function, class or file does beyond computing: database and external reads and writes, resources, global and hidden state",
        "examples": ["effects app/features/projects/service.py", "effects create_project --kind write"],
    },
    "schema": {
        "run": schema,
        "help": "a table's store and columns with their identities, and the endpoints that read or write it",
        "examples": ["schema projects", "schema ProjectMembership"],
    },
    "behaviour": {
        "run": behaviours,
        "help": "the behaviours (routes, lifespans, failure handling), or what one runs",
        "examples": ["behaviour", "behaviour failure", 'behaviour "GET /api/v1/health/ready"'],
    },
    "metrics": {
        "run": metrics,
        "help": "a function's, class's or file's measurements against their limits, with explanations (and dimensions, for a function)",
        "examples": ["metrics get_grant", "metrics PermissionGuard", "metrics app/core/app.py"],
    },
    "findings": {
        "run": findings,
        "help": "FlowCheck findings inside a function, class or file (runs the full analysis)",
        "examples": ["findings app/api/errors.py", "findings log_exception --rule FF-R8"],
    },
    "tokens": {
        "run": token_counts,
        "help": "semantic-token totals (no layout, comments or docstrings) for the app, a directory, file or definition, broken down one level",
        "examples": [
            "tokens",
            "tokens app/features --by-file",
            "tokens app/features/surveys/service.py",
            "tokens create_project",
            "tokens app/api/errors.py:104",
        ],
    },
    "constraints": {
        "run": constraints_for,
        "help": "a file's architectural role and domain, and the declared import rules that apply to it",
        "examples": ["constraints app/features/surveys/routes.py"],
    },
}


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(
        prog="flowcheck query",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Ask precise questions about the application: where things are, how they connect, what they depend on, how complex they are.",
        epilog=f"{TARGETS}\n\nEvery answer gives file:line locations. Add --json for structured output.\nRun `flowcheck query QUESTION -h` for a question's options and examples.",
    )
    top.add_argument("--root", type=Path, default=Path.cwd(), help="repository root (default: current directory)")
    top.add_argument("--json", action="store_true", help="print structured JSON instead of text")
    questions = top.add_subparsers(dest="question", required=True, metavar="QUESTION", title="questions")
    for name, spec in QUESTIONS.items():
        examples = "\n".join(f"  flowcheck query {example}" for example in spec["examples"])
        sub = questions.add_parser(
            name,
            help=spec["help"],
            description=spec["help"][0].upper() + spec["help"][1:] + ".",
            formatter_class=argparse.RawDescriptionHelpFormatter,
            epilog=f"{TARGETS}\n\nexamples:\n{examples}",
        )
        sub.add_argument("--root", type=Path, default=argparse.SUPPRESS, help=argparse.SUPPRESS)
        sub.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="print structured JSON instead of text")
        sub.add_argument("--limit", type=int, default=40, help="most results to list (default: 40)")
        if name == "path":
            sub.add_argument("source", metavar="SOURCE")
            sub.add_argument("target", metavar="TARGET")
        elif name == "flow":
            sub.add_argument("location", metavar="FILE:LINE")
        elif name == "behaviour":
            sub.add_argument("name", nargs="?", metavar="NAME", help="part of a behaviour's name (omit to list them)")
        elif name == "schema":
            sub.add_argument("name", metavar="TABLE", help="a table name (projects) or ORM model (ProjectMembership)")
        elif name == "tokens":
            sub.add_argument("target", nargs="?", metavar="TARGET", help="a TARGET or any directory (default: app)")
            sub.add_argument("--by-file", action="store_true", help="for a directory, list every file instead of its immediate entries")
        elif name == "system":
            sub.add_argument(
                "name",
                nargs="?",
                metavar="NAME",
                help="an identity (SurveyId), a table or model (surveys), or part of an endpoint (omit for the overview)",
            )
        else:
            sub.add_argument("target", metavar="TARGET")
        if name in {"callers", "callees", "graph", "path"}:
            default = "calls" if name in {"callers", "callees"} else "calls,references,imports,inherits,framework"
            sub.add_argument("--relations", default=default, help=f"comma-separated, from {', '.join(RELATIONS)} (default: {default})")
        if name in {"callers", "callees", "graph"}:
            sub.add_argument("--depth", type=int, default=1, help="how many steps to follow (default: 1)")
        if name == "graph":
            sub.add_argument(
                "--direction", choices=["out", "in", "both"], default="out", help="follow relations from the target, to it, or both (default: out)"
            )
            sub.add_argument("--mermaid", action="store_true", help="print a Mermaid flowchart")
            sub.add_argument("--include-inner", action="store_true", help="also start from everything defined inside the target")
        if name == "effects":
            sub.add_argument("--kind", default="", help=f"only these kinds, comma-separated (default: {EFFECT_KINDS})")
        if name == "operations":
            sub.add_argument(
                "--kind",
                default="",
                help="only these kinds, comma-separated (read, write, validation, delegation, acquire, release, global_state, dispatch, hidden_input, conversion, compute, call)",
            )
        if name == "cfg":
            sub.add_argument("--mermaid", action="store_true", help="print a Mermaid flowchart")
        if name == "findings":
            sub.add_argument("--rule", default="", help="only rules whose id starts with this (FF-R8, FF-C-004)")
    return top


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    index = Index(analysis_root(args.root))
    try:
        data, text = QUESTIONS[args.question]["run"](index, args)
    except QueryError as error:
        if args.json:
            print(json.dumps({"question": args.question, "error": str(error)}))
        else:
            print(f"flowcheck query {args.question}: {error}", file=sys.stderr)
        return 2
    finally:
        index.close()
    if args.json:
        print(json.dumps({"question": args.question, **data}, indent=2, default=str))
    else:
        print("\n".join(text))
    return 0
