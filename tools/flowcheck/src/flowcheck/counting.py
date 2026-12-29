"""Count interfaces a caller sees, preserving the functions behind each one.

A helper belongs behind an entry point only when every known path to it
passes through that entry point. References and framework entries participate
in that decision too: a callback escaping a function is another consumer.
This measures encapsulation in the known graph, not correctness or purity.
"""

import networkx as nx
from astroid import nodes

from flowcheck.syntax import body_call


def forwarding(function) -> bool:
    body = [n for n in function.body if not (isinstance(n, nodes.Expr) and isinstance(n.value, nodes.Const))]
    return (
        len(body) == 1 and isinstance(body[0], nodes.Return) and body_call(body[0]) is not None and len(list(body[0].nodes_of_class(nodes.Call))) == 1
    )


class FunctionCounter:
    def __init__(self, graph: nx.DiGraph, roots=(), references=(), forwarders=()):
        self.graph = graph.copy()
        self.forwarders = set(forwarders) - set(roots)
        consumers = graph.copy()
        consumers.add_edges_from(references)
        outside = object()
        consumers.add_node(outside)
        consumers.add_edges_from((outside, root) for root in roots if root in consumers)
        # Disconnected functions are potential callers too. A source cycle
        # has no privileged entry, so all its members remain possible entries.
        components = nx.condensation(consumers.subgraph(set(consumers) - {outside}))
        for component in components:
            if not components.in_degree(component):
                consumers.add_edges_from((outside, member) for member in components.nodes[component]["members"])
        self.parents = nx.immediate_dominators(consumers, outside)
        self._functions = {}

    def measure(self, functions: set[str], roots) -> dict:
        roots = set(roots)
        # Measuring a pass-through wrapper expands what it delegates to. It
        # cannot earn a cheaper score simply by adding a new outer function.
        pending = list(roots)
        while pending:
            root = pending.pop()
            if root in self.forwarders:
                for target in self.graph.successors(root):
                    if target in functions and target not in roots:
                        roots.add(target)
                        pending.append(target)
        owners = {}

        def owner(name):
            trail = []
            while name not in owners:
                trail.append(name)
                parent = self.parents.get(name)
                # A flat fan-out of private leaf helpers is the root's own
                # implementation, rather than a list of extra interfaces.
                leaf = name in self.graph and not self.graph.out_degree(name)
                if name in roots or (parent in roots and not leaf) or parent not in functions or parent == name:
                    owners[name] = name
                    break
                name = parent
            entry = owners[name]
            for member in trail:
                owners[member] = entry
            return entry

        groups = {}
        for name in sorted(functions):
            groups.setdefault(owner(name), []).append(name)
        detail = []
        penalty = 0
        for entry, members in sorted(groups.items()):
            components = nx.condensation(self.graph.subgraph(members))
            lengths = {}
            for component in nx.topological_sort(components):
                lengths[component] = len(components.nodes[component]["members"]) + max(
                    (lengths[parent] for parent in components.predecessors(component)), default=0
                )
            depth = max(lengths.values(), default=1) - 1
            # One fan-out from the entry to its implementation is free.
            # Deeper layers cost points; a recursive component costs at least
            # its size, rather than disappearing behind a zero-length cycle.
            extra = max(0, depth - 1)
            penalty += extra
            detail.append({"entry_point": entry, "functions": members, "depth": depth, "nesting_penalty": extra})
        return {
            "function_score": len(groups) + penalty,
            "boundary_count": len(groups),
            "nesting_penalty": penalty,
            "function_groups": detail,
        }

    def function(self, name: str) -> dict:
        if name not in self._functions:
            measured = self.measure({name} | nx.descendants(self.graph, name), {name})
            targets = set(self.graph.successors(name))
            measured["fan_out"] = sum(
                group["entry_point"] != name and bool(targets & set(group["functions"])) for group in measured["function_groups"]
            )
            self._functions[name] = measured
        return self._functions[name]
