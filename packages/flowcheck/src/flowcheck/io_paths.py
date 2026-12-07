"""Bounded I/O views of existing CFGs and classified application calls.

Stop at recognized I/O boundaries; never inspect a library implementation.
Paths describe syntactic alternatives, not proven feasible executions or
network round trips. Implicit library exceptions are not enumerated.
"""

from typing import Any

from astroid import nodes

from flowcheck import vocabulary as v
from flowcheck.cfg import ENTRY, EXIT, RAISE
from flowcheck.syntax import FUNCTION

MAX_PATHS = 24
MAX_STEPS = 64
MAX_DEPTH = 12
MAX_VISITS = 4000


class Paths:
    def __init__(self, project):
        self.project = project
        self.operations = project.facts.operations
        self.notes: set[str] = set()
        self.visits = 0
        self.targets: dict[tuple[str, int], set[str]] = {}
        for edge in project.execution().edges:
            if edge.kind in {"call", "await"} and edge.target in project.functions:
                self.targets.setdefault((edge.source.path, edge.source.line), set()).add(edge.target)

    def event(self, node, resource, target) -> dict[str, Any]:
        return {"resource": resource, "target": target, "file": self.project.paths[node.root().name], "line": node.lineno or 1}

    def calls(self, node):
        # Compound statements evaluate only their own expressions here; their
        # bodies already have CFG nodes. Keep argument calls before their caller.
        for child in node.get_children():
            if getattr(child, "is_statement", False) or isinstance(child, (nodes.ExceptHandler, nodes.MatchCase, nodes.Lambda, *FUNCTION)):
                continue
            if isinstance(child, (nodes.IfExp, nodes.BoolOp, nodes.ListComp, nodes.SetComp, nodes.DictComp, nodes.GeneratorExp)):
                if any(child.nodes_of_class(nodes.Call)):
                    self.notes.add(f"Conditional or deferred expression calls not expanded at {child.root().name}:{child.lineno}")
                continue
            yield from self.calls(child)
            if isinstance(child, nodes.Call):
                yield child

    def invocation(self, call, stack):
        operation = self.operations.at(call)
        target = self.project.resolve(call.func)
        if operation and operation.resource and operation.kind in {"read", "write"}:
            return [([self.event(call, operation.resource, target or call.func.as_string())], [], EXIT)]
        if operation and operation.resource:
            return [([], [], EXIT)]  # resource setup/cleanup is not an I/O call
        if operation and operation.kind == "compute":
            return [([], [], EXIT)]  # existing purity analysis already excludes I/O
        targets = {target} if target in self.project.functions else set()
        if not targets:
            path = self.project.paths[call.root().name]
            candidates = self.targets.get((path, call.lineno), set())
            if isinstance(call.func, nodes.Attribute):
                candidates = {name for name in candidates if name.rsplit(".", 1)[-1] == call.func.attrname}
            # Source locations have line precision. Multiple calls on a line
            # must not be assigned an arbitrary interpreted target.
            statement_calls = list(call.statement().nodes_of_class(nodes.Call))
            if len(statement_calls) == 1:
                targets = candidates
        if targets:
            return [outcome for name in sorted(targets) for outcome in self.function(name, stack)]
        if (operation and operation.kind in {"validation", "conversion", "compute"}) or target in v.PURE_FUNCTIONS or target in v.PURE_CALLS:
            return [([], [], EXIT)]
        self.notes.add(f"Unexpanded call {target or call.func.as_string()} at {call.root().name}:{call.lineno}")
        return [([self.event(call, "unknown", target or call.func.as_string())], [], EXIT)]

    def function(self, name, stack=()):
        if name in stack or len(stack) >= MAX_DEPTH:
            self.notes.add(f"Recursion/delegation bound reached at {name}")
            return [([], [], "bounded")]
        function = self.project.functions[name]
        graph = self.project.facts.cfg(function).graph
        pending = [(ENTRY, [], [], frozenset())]
        found = []
        while pending and len(found) < MAX_PATHS:
            node, steps, conditions, seen = pending.pop()
            self.visits += 1
            if self.visits > MAX_VISITS or len(steps) >= MAX_STEPS:
                self.notes.add("Path traversal/operation budget reached")
                found.append((steps, conditions, "bounded"))
                break
            if node in {EXIT, RAISE}:
                found.append((steps, conditions, node))
                continue
            repeated = node in seen
            if repeated:
                self.notes.add(f"Loop repetition not expanded in {name}; counts show zero or one iteration")
            variants = [(steps, conditions, EXIT)]
            if node != ENTRY and not repeated and not isinstance(node, (*FUNCTION, nodes.ClassDef)):
                for call in self.calls(node):
                    combined = []
                    for prefix, guards, end in variants:
                        if end != EXIT:
                            combined.append((prefix, guards, end))
                            continue
                        for suffix, tests, stop in self.invocation(call, (*stack, name)):
                            joined = prefix + suffix
                            if len(joined) > MAX_STEPS:
                                self.notes.add("Operation display budget reached")
                                joined, stop = joined[:MAX_STEPS], "bounded"
                            combined.append((joined, guards + tests, stop))
                            if len(combined) >= MAX_PATHS:
                                break
                    if len(combined) >= MAX_PATHS:
                        self.notes.add("Expression path budget reached")
                    variants = combined[:MAX_PATHS]
            for prefix, guards, end in variants:
                if end == "bounded":
                    found.append((prefix, guards, end))
                    continue
                edges = []
                for target_node in graph.successors(node):
                    kinds = graph.edges[node, target_node]["kinds"]
                    if end == RAISE:
                        if not kinds & {"exception", "raise", "reraise"}:
                            continue
                    elif kinds == {"exception"}:
                        continue
                    if repeated and kinds & {"loop", "back", "continue", "true"}:
                        continue
                    edges.append((target_node, kinds))
                if not edges:
                    found.append((prefix, guards, RAISE if end == RAISE else "bounded"))
                if len(edges) > 1 and (end == RAISE or isinstance(node, nodes.Raise)):
                    self.notes.add(f"Exception dispatch is conservative in {name}; handler alternatives may overlap")
                for target_node, kinds in reversed(edges):
                    tests = guards
                    if node != ENTRY and isinstance(node, nodes.If) and kinds & {"true", "false"}:
                        tests = [*guards, f"{node.test.as_string()[:100]} = {'true' if 'true' in kinds else 'false'}"]
                    pending.append((target_node, prefix, tests, seen | {node}))
                if len(pending) > MAX_PATHS * MAX_STEPS:
                    self.notes.add("Pending path budget reached")
                    pending = pending[: MAX_PATHS * MAX_STEPS]
        if pending:
            self.notes.add("Path display budget reached")
        return found

    def summary(self, name) -> dict[str, Any]:
        variants = self.function(name)
        grouped = {}
        for steps, conditions, end in variants:
            key = (tuple((step["resource"], step["target"], step["file"], step["line"]) for step in steps), end)
            if key not in grouped:
                grouped[key] = {
                    "steps": steps,
                    "conditions": [],
                    "exit": end,
                    "database": sum(step["resource"] == "database" for step in steps),
                    "external": sum(step["resource"] == "external" for step in steps),
                }
            if conditions not in grouped[key]["conditions"]:
                grouped[key]["conditions"].append(conditions)
        return {
            "paths": list(grouped.values()),
            "complete": not self.notes,
            "notes": sorted(self.notes),
            "scope": "Handler and application helpers; recognized I/O boundaries. Implicit library failures are not enumerated. Counts are boundary calls, not network requests.",
        }


def render(summary: dict[str, Any]) -> str:
    lines = [summary.get("route", summary.get("symbol", "I/O paths"))]
    if not summary["complete"]:
        lines.append("Partial view: counts include known boundary calls only")
    for index, path in enumerate(summary["paths"], 1):
        lines.append(f"+- path {index} [{path['database']} DB, {path['external']} external]")
        unknown = sum(step["resource"] == "unknown" for step in path["steps"])
        if unknown:
            lines.append(f"|  {unknown} unknown calls; external counts are incomplete")
        for conditions in path["conditions"][:3]:
            if conditions:
                lines.append("|  when " + " and ".join(conditions))
        if len(path["conditions"]) > 3:
            lines.append(f"|  ... {len(path['conditions']) - 3} more branch alternatives with the same I/O sequence")
        for step in path["steps"]:
            label = {"database": "DB", "external": "API/external", "unknown": "?"}[step["resource"]]
            lines.append(f"|  -> {label}: {step['target']}")
        lines.append(f"|  -> {path['exit']}")
    if not summary["complete"]:
        lines.append("Partial view: " + "; ".join(summary["notes"][:4]))
    return "\n".join(lines)


def routes(project) -> list[dict[str, Any]]:
    found = []
    for entry in project.execution().entries:
        if entry.phase != "handler" or not entry.context.startswith("request:") or entry.symbol not in project.functions:
            continue
        function = project.functions[entry.symbol]
        row = Paths(project).summary(entry.symbol)
        row.update(
            route=entry.context.removeprefix("request:").replace(":", " ", 1),
            symbol=entry.symbol,
            file=entry.source.path,
            line=function.fromlineno,
            start_line=function.decorators.fromlineno if function.decorators else function.lineno,
            end_line=function.fromlineno,
        )
        row["text"] = render(row)
        found.append(row)
    return found
