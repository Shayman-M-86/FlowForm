"""The declarative architecture engine: rules in ``architecture.toml``.

A rule is metadata plus constraints. A constraint selects target files by path
pattern (with ``{name}`` captures) and restricts their relations: who may
import them (consumers), what they may import (dependencies), which roles they
have, which roles each group must contain, and whether imports among them may
form cycles. The primitives are implemented once here; the architecture is
data. See the comment block in ``architecture.toml`` for the vocabulary.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

import networkx as nx
from astroid import nodes

from flowcheck import architecture as a
from flowcheck.graphs import type_checking_only
from flowcheck.operations import KINDS
from flowcheck.registry import Hit, Location, hit
from flowcheck.sites import import_sites

PATTERN_KEYS = (
    "target",
    "exclude",
    "allowed_consumers",
    "forbidden_consumers",
    "allowed_dependencies",
    "forbidden_dependencies",
    "allowed_calls",
    "allowed_constructions",
)
ROLE_KEYS = ("allowed_roles", "require_roles")
# Operation kinds (operations.py) a constraint can forbid its targets to perform.
OPERATION_KEYS = ("forbidden_operations",)
FLAG_KEYS = ("transitive", "acyclic", "type_checking")
COUNT_KEYS = ("min_consumers", "max_consumers")
TEXT_KEYS = ("group_by", "message", "suggestion")
RULE_KEYS = (
    "id",
    "root_cause",
    "severity",
    "detection",
    "message",
    "suggestion",
    "constraint",
)


@dataclass(frozen=True)
class Constraint:
    target: tuple[str, ...]
    exclude: tuple[str, ...] = ()
    group_by: str = ""
    allowed_consumers: tuple[str, ...] | None = None
    forbidden_consumers: tuple[str, ...] = ()
    min_consumers: int | None = None
    max_consumers: int | None = None
    allowed_dependencies: tuple[str, ...] | None = None
    forbidden_dependencies: tuple[str, ...] = ()
    transitive: bool = False
    allowed_roles: tuple[str, ...] | None = None
    require_roles: tuple[str, ...] = ()
    acyclic: bool = False
    type_checking: bool = False
    allowed_calls: tuple[str, ...] | None = None
    allowed_constructions: tuple[str, ...] | None = None
    forbidden_operations: tuple[str, ...] = ()
    message: str = ""
    suggestion: str = ""


@dataclass(frozen=True)
class DeclaredRule:
    id: str
    severity: str
    detection: str
    message: str
    suggestion: str
    root_cause: str = "R3"
    constraints: tuple[Constraint, ...] = field(default_factory=tuple)


# Loading -------------------------------------------------------------------------


def load(declared: dict[str, Any]) -> list[DeclaredRule]:
    """Validate and parse the ``[[rule]]`` tables; errors name the place."""
    roles = {name for _, name in a.ROLES}
    rules = []
    for index, item in enumerate(declared.get("rule", [])):
        where = f"{a.ARCHITECTURE_FILE}: rule #{index + 1}"
        if unknown := item.keys() - set(RULE_KEYS):
            raise ValueError(f"{where}: unknown keys {sorted(unknown)}")
        missing = [key for key in ("id", "severity", "detection", "message", "suggestion") if key not in item]
        if missing:
            raise ValueError(f"{where}: missing {missing}")
        where = f"{a.ARCHITECTURE_FILE}: {item['id']}"
        if item["severity"] not in {"error", "warning"}:
            raise ValueError(f"{where}: severity must be error or warning")
        constraints = tuple(constraint(entry, f"{where} constraint #{n + 1}", roles) for n, entry in enumerate(item.get("constraint", [])))
        if not constraints:
            raise ValueError(f"{where}: needs at least one [[rule.constraint]]")
        rules.append(
            DeclaredRule(
                id=item["id"],
                severity=item["severity"],
                detection=item["detection"],
                message=item["message"],
                suggestion=item["suggestion"],
                root_cause=item.get("root_cause", "R3"),
                constraints=constraints,
            )
        )
    return rules


def constraint(entry: dict[str, Any], where: str, roles: set[str]) -> Constraint:
    known = {*PATTERN_KEYS, *ROLE_KEYS, *FLAG_KEYS, *COUNT_KEYS, *TEXT_KEYS, *OPERATION_KEYS}
    if unknown := entry.keys() - known:
        raise ValueError(f"{where}: unknown keys {sorted(unknown)}")
    if not entry.get("target"):
        raise ValueError(f"{where}: target is required")
    values: dict[str, Any] = {}
    for key in (*PATTERN_KEYS, *ROLE_KEYS):
        if key in entry:
            value = entry[key]
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                raise ValueError(f"{where}: {key} must be a list of strings")
            values[key] = tuple(value)
    for key in OPERATION_KEYS:
        if key in entry:
            value = entry[key]
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                raise ValueError(f"{where}: {key} must be a list of strings")
            if unknown_kinds := set(value) - set(KINDS):
                raise ValueError(f"{where}: {key} names unknown operation kinds {sorted(unknown_kinds)}; expected {', '.join(KINDS)}")
            values[key] = tuple(value)
    for key in ROLE_KEYS:
        if unknown_roles := set(values.get(key, ())) - roles:
            raise ValueError(f"{where}: {key} names unknown roles {sorted(unknown_roles)}")
    for key in FLAG_KEYS:
        if key in entry:
            if not isinstance(entry[key], bool):
                raise ValueError(f"{where}: {key} must be true or false")
            values[key] = entry[key]
    for key in COUNT_KEYS:
        if key in entry:
            if not isinstance(entry[key], int) or entry[key] < 0:
                raise ValueError(f"{where}: {key} must be a non-negative integer")
            values[key] = entry[key]
    for key in TEXT_KEYS:
        if key in entry:
            values[key] = str(entry[key])
    result = Constraint(**values)
    captured = {name for p in result.target for name in a.compile_pattern(p).groupindex}
    if result.group_by and result.group_by not in captured:
        raise ValueError(f"{where}: group_by {result.group_by!r} is not captured by target")
    if result.require_roles and not result.group_by:
        raise ValueError(f"{where}: require_roles needs group_by")
    return result


# The project's facts -----------------------------------------------------------


@dataclass(frozen=True)
class Edge:
    importer: str  # repository path
    imported: str  # repository path, or the external module name
    external: bool
    node: nodes.NodeNG  # the import statement
    type_checking: bool


def edges(project) -> list[Edge]:
    """Every direct import between files, with its statement."""
    found = []
    for site in import_sites(project):
        importer = project.paths[site.module]
        imported = project.paths.get(site.imported)
        found.append(
            Edge(
                importer,
                imported or site.imported,
                imported is None,
                site.node,
                type_checking_only(site.node),
            )
        )
    return found


@dataclass
class Selection:
    """The constraint's target files, their captures and groups."""

    captures: dict[str, dict[str, str]]  # path -> captured names
    groups: dict[str, list[str]]  # group key -> sorted paths

    def key(self, path: str) -> str:
        return self.captures[path].get("__group__", path)


def select(rule: Constraint, paths) -> Selection:
    captures: dict[str, dict[str, str]] = {}
    for path in sorted(paths):
        if rule.exclude and a.matches(path, rule.exclude):
            continue
        for pattern in rule.target:
            if (values := a.capture(path, pattern)) is not None:
                if rule.group_by:
                    values = {**values, "__group__": values[rule.group_by]}
                captures[path] = values
                break
    groups: dict[str, list[str]] = defaultdict(list)
    for path, values in captures.items():
        groups[values.get("__group__", path)].append(path)
    return Selection(captures, dict(groups))


# Evaluation ----------------------------------------------------------------------


def evaluate(rule: Constraint, project, all_edges: list[Edge]) -> list[Hit]:
    selection = select(rule, project.paths.values())
    if not selection.captures:
        return []
    live = [e for e in all_edges if rule.type_checking or not e.type_checking]
    found: list[Hit] = []
    found += consumer_hits(rule, selection, live, project)
    found += dependency_hits(rule, selection, live, project)
    found += role_hits(rule, selection, project)
    found += cycle_hits(rule, selection, live)
    found += call_hits(rule, selection, project)
    return found


# Call contracts ---------------------------------------------------------------------


def callee(project, function, call) -> str:
    """The app function or class a call runs: resolved by name, or a method on a
    parameter whose annotation names an app class (an injected service:
    ``projects.create_project(...)`` with ``projects: NamedDependency[ProjectService]``)."""
    target = project.resolve(call.func) if isinstance(call.func, (nodes.Name, nodes.Attribute)) else ""
    if target in project.functions or target in project.classes:
        return target
    if isinstance(call.func, nodes.Attribute) and isinstance(call.func.expr, nodes.Name):
        for argument, annotation in zip(function.args.args or [], function.args.annotations or [], strict=False):
            if argument.name != call.func.expr.name or annotation is None:
                continue
            for name in annotation.nodes_of_class((nodes.Name, nodes.Attribute)):
                cls = project.resolve(name)
                if cls in project.classes and f"{cls}.{call.func.attrname}" in project.functions:
                    return f"{cls}.{call.func.attrname}"
    return ""


def call_hits(rule: Constraint, selection: Selection, project) -> list[Hit]:
    """Calls by the target files' functions to app code outside
    ``allowed_calls``, constructions of app classes outside
    ``allowed_constructions``, and operations of ``forbidden_operations`` kinds
    performed directly."""
    if rule.allowed_calls is None and rule.allowed_constructions is None and not rule.forbidden_operations:
        return []
    found = []
    operations = project.facts.operations
    for name, function in sorted(project.functions.items()):
        path = project.paths[function.root().name]
        if path not in selection.captures:
            continue
        values = selection.captures[path]
        for call in project.calls.get(name, ()):
            target = callee(project, function, call)
            if target:
                where = project.paths[(project.functions.get(target) or project.classes[target]).root().name]
                if target in project.classes:
                    allowed = rule.allowed_constructions
                    if allowed is not None and not a.matches(where, allowed, values):
                        found.append(
                            hit(call, f"{name} constructs {target} ({where})", f"Allowed constructions: {', '.join(bound(allowed, values))}")
                        )
                    continue
                allowed = rule.allowed_calls
                if allowed is not None and not a.matches(where, allowed, values) and where != path:
                    found.append(hit(call, f"{name} calls {target} ({where})", f"Allowed calls: {', '.join(bound(allowed, values))}"))
        # Operations it performs itself (a session query, a `with session.begin()`);
        # calls into app code are governed by allowed_calls above.
        for operation in operations.of(name):
            if operation.kind in rule.forbidden_operations and operation.target not in project.functions:
                found.append(
                    hit(operation.node, f"{name} performs {operation.describe()} itself", f"Forbidden here: {', '.join(rule.forbidden_operations)}")
                )
    return found


def consumer_hits(rule: Constraint, selection: Selection, live: list[Edge], project) -> list[Hit]:
    restricted = rule.allowed_consumers is not None or rule.forbidden_consumers or rule.min_consumers is not None or rule.max_consumers is not None
    if not restricted:
        return []
    found = []
    consumers: dict[str, dict[str, Edge]] = defaultdict(dict)
    for edge in live:
        if edge.external or edge.imported not in selection.captures:
            continue
        group = selection.key(edge.imported)
        if edge.importer in selection.groups[group]:
            continue  # the target's own group is not a consumer
        values = selection.captures[edge.imported]
        consumers[group].setdefault(edge.importer, edge)
        allowed = rule.allowed_consumers
        if allowed is not None and not a.matches(edge.importer, allowed, values):
            found.append(import_hit(edge, f"Allowed consumers: {', '.join(bound(allowed, values))}"))
        elif rule.forbidden_consumers and a.matches(edge.importer, rule.forbidden_consumers, values):
            found.append(
                import_hit(
                    edge,
                    f"Forbidden consumers: {', '.join(bound(rule.forbidden_consumers, values))}",
                )
            )
    for group, files in selection.groups.items():
        importers = sorted(consumers.get(group, {}))
        if rule.max_consumers is not None and len(importers) > rule.max_consumers:
            for importer in importers[rule.max_consumers :]:
                found.append(
                    import_hit(
                        consumers[group][importer],
                        f"{len(importers)} consumers, at most {rule.max_consumers} allowed: {', '.join(importers)}",
                    )
                )
        if rule.min_consumers is not None and len(importers) < rule.min_consumers:
            found.append(
                file_hit(
                    project,
                    files[0],
                    f"{group} has {len(importers)} consumers, at least {rule.min_consumers} expected",
                )
            )
    return found


def dependency_hits(rule: Constraint, selection: Selection, live: list[Edge], project) -> list[Hit]:
    if rule.allowed_dependencies is None and not rule.forbidden_dependencies:
        return []
    found = []
    internal = nx.DiGraph((e.importer, e.imported) for e in live if not e.external)
    for edge in live:
        if edge.importer not in selection.captures:
            continue
        values = selection.captures[edge.importer]
        if edge.imported in selection.groups[selection.key(edge.importer)]:
            continue  # within its own group
        if forbidden(edge.imported, edge.external, rule.forbidden_dependencies, values):
            found.append(
                import_hit(
                    edge,
                    f"Forbidden dependencies: {', '.join(bound(rule.forbidden_dependencies, values))}",
                )
            )
            continue
        allowed = rule.allowed_dependencies
        if allowed is not None and not edge.external and not a.matches(edge.imported, allowed, values):
            found.append(import_hit(edge, f"Allowed dependencies: {', '.join(bound(allowed, values))}"))
            continue
        if rule.transitive and not edge.external and edge.imported in internal:
            for reached in sorted(nx.descendants(internal, edge.imported)):
                if forbidden(reached, False, rule.forbidden_dependencies, values):
                    chain = nx.shortest_path(internal, edge.imported, reached)
                    found.append(
                        import_hit(
                            edge,
                            "Reaches a forbidden dependency through: " + " -> ".join([edge.importer, *chain]),
                        )
                    )
                    break
    return found


def forbidden(imported: str, external: bool, patterns, values) -> bool:
    for pattern in patterns:
        if "/" in pattern:  # an app file pattern
            if not external and a.matches(imported, [pattern], values):
                return True
        elif external and (imported == pattern or imported.startswith(pattern + ".")):
            return True
    return False


def role_hits(rule: Constraint, selection: Selection, project) -> list[Hit]:
    found = []
    if rule.allowed_roles is not None:
        for path in selection.captures:
            if a.role(path) not in rule.allowed_roles:
                found.append(
                    file_hit(
                        project,
                        path,
                        f"{path} has role {a.role(path) or 'none'}",
                        "Allowed roles: " + ", ".join(rule.allowed_roles),
                    )
                )
    for group, files in selection.groups.items():
        present = {a.role(path) for path in files}
        if missing := [r for r in rule.require_roles if r not in present]:
            patterns = [p for p, name in a.ROLES if name in missing]
            found.append(
                file_hit(
                    project,
                    files[0],
                    f"{rule.group_by} {group} has no {', '.join(missing)} module",
                    "Expected: " + ", ".join(patterns),
                )
            )
    return found


def cycle_hits(rule: Constraint, selection: Selection, live: list[Edge]) -> list[Hit]:
    if not rule.acyclic:
        return []
    targets = selection.captures
    edges_in = [e for e in live if not e.external and e.importer in targets and e.imported in targets]
    found = []
    if rule.group_by:
        groups = nx.DiGraph()
        for e in edges_in:
            source, target = selection.key(e.importer), selection.key(e.imported)
            if source != target:
                groups.add_edge(source, target)
        for e in edges_in:
            source, target = selection.key(e.importer), selection.key(e.imported)
            if source < target and nx.has_path(groups, target, source):
                cycle = [source, *nx.shortest_path(groups, target, source)]
                found.append(
                    import_hit(
                        e,
                        f"{rule.group_by.capitalize()}s depend on each other: " + " -> ".join(cycle),
                        f"{e.importer} imports {e.imported}",
                    )
                )
        return found
    graph = nx.DiGraph((e.importer, e.imported) for e in edges_in)
    for component in nx.strongly_connected_components(graph):
        if len(component) < 2:
            continue
        first = min(component)
        for e in edges_in:
            if e.importer == first and e.imported in component:
                cycle = [first, *nx.shortest_path(graph, e.imported, first)]
                found.append(import_hit(e, "Import cycle: " + " -> ".join(cycle)))
    return found


# Reports -------------------------------------------------------------------------


def import_hit(edge: Edge, *evidence: str) -> Hit:
    return hit(
        edge.node,
        f"{edge.importer} imports {edge.imported}",
        *evidence,
        symbol="<module>",
    )


def file_hit(project, path: str, *evidence: str) -> Hit:
    # A file-level finding sits on line 1; the anchor is the path itself.
    return Hit(
        node=project.modules[project.module_of[path]],
        evidence=tuple(evidence),
        location=Location(path, 1, "<module>"),
        anchor=path,
    )


def bound(patterns, values) -> list[str]:
    return [a.bind(p, {k: v for k, v in values.items() if k != "__group__"}) for p in patterns]
