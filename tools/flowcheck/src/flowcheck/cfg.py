"""Control-flow graphs: every path a function's execution can take.

Value provenance (flows.py) says which conditions decide whether code runs.
A control-flow graph says in which *order* statements can run, including the
paths exceptions take, so rules can ask path questions: is this resource
released on every path out of the function, is this condition already known
when it is tested again?

One node per statement, plus three ends: ``ENTRY``, ``EXIT`` (a normal return
or falling off the end) and ``RAISE`` (an exception leaving the function).
Edges carry ``kinds``, every way control passes along them:

    next        the following statement
    true/false  the branches of an ``if`` or a loop test
    loop        into a loop body; ``back`` returns to the loop head
    done        a loop finishing normally (into its ``else``, or past it)
    break, continue, return
    case        into a ``match`` case; ``nomatch`` when none applies
    enter       into a ``with`` body
    exception   a statement that calls, awaits, asserts or subscripts may raise:
                to the innermost handler, ``finally``, or ``RAISE``
    raise       an explicit ``raise``
    reraise     out of a ``finally`` block towards the outer handler

Returns and exceptions inside ``try`` pass through its ``finally`` block.
Nested functions and classes are single statements: their bodies have their
own graphs.
"""

from dataclasses import dataclass, field

import networkx as nx
from astroid import nodes

from flowcheck.syntax import FUNCTION

ENTRY, EXIT, RAISE = "ENTRY", "EXIT", "RAISE"
ENDS = (EXIT, RAISE)
MAY_RAISE = (nodes.Call, nodes.Await, nodes.Subscript, nodes.BinOp)


@dataclass
class Frame:
    """Where control goes from inside the statements being built."""

    handlers: list = field(default_factory=list)  # exception targets, innermost last
    finals: list = field(default_factory=list)  # first statements of enclosing finally blocks
    loops: list = field(default_factory=list)  # (head, breaks) of enclosing loops


class CFG:
    def __init__(self, function):
        self.function = function
        self.graph = nx.DiGraph()
        self.graph.add_nodes_from((ENTRY, EXIT, RAISE))
        frame = Frame()
        exits = self.block(function.body, [(ENTRY, "next")], frame)
        self.connect(exits, EXIT)

    # Building ---------------------------------------------------------------------

    def edge(self, source, target, kind: str) -> None:
        """Add an edge, keeping every way control passes along it."""
        if self.graph.has_edge(source, target):
            self.graph.edges[source, target]["kinds"].add(kind)
        else:
            self.graph.add_edge(source, target, kinds={kind})

    def connect(self, sources, target) -> None:
        for source, kind in sources:
            self.edge(source, target, kind)

    def raises(self, node, frame: Frame, kind: str = "exception") -> None:
        for handler in frame.handlers[-1] if frame.handlers else [RAISE]:
            self.edge(node, handler, kind)

    @staticmethod
    def may_raise(node) -> bool:
        own = [child for child in node.get_children() if not isinstance(child, list)]
        for child in own:
            if isinstance(child, (*FUNCTION, nodes.ClassDef, nodes.Lambda)):
                continue
            if getattr(child, "is_statement", False):
                continue
            if isinstance(child, MAY_RAISE) or any(True for _ in child.nodes_of_class(MAY_RAISE)):
                return True
        return False

    def block(self, statements, sources, frame: Frame):
        for statement in statements:
            sources = self.statement(statement, sources, frame)
        return sources

    def statement(self, node, sources, frame: Frame):
        self.connect(sources, node)
        if isinstance(node, nodes.Return):
            if node.value is not None and self.may_raise(node):
                self.raises(node, frame)
            self.edge(node, frame.finals[-1] if frame.finals else EXIT, "return")
            return []
        if isinstance(node, nodes.Raise):
            self.raises(node, frame, "raise")
            return []
        if isinstance(node, nodes.Assert):
            self.raises(node, frame, "raise")
            return [(node, "next")]
        if isinstance(node, (nodes.Break, nodes.Continue)):
            if frame.loops:
                head, breaks = frame.loops[-1]
                if isinstance(node, nodes.Break):
                    breaks.append((node, "break"))
                else:
                    self.edge(node, head, "continue")
            return []
        if isinstance(node, nodes.If):
            if self.may_raise(node.test):
                self.raises(node, frame)
            body = self.block(node.body, [(node, "true")], frame)
            orelse = self.block(node.orelse, [(node, "false")], frame) if node.orelse else [(node, "false")]
            return body + orelse
        if isinstance(node, (nodes.For, nodes.AsyncFor, nodes.While)):
            self.raises(node, frame)
            breaks: list = []
            frame.loops.append((node, breaks))
            body = self.block(node.body, [(node, "loop")], frame)
            frame.loops.pop()
            for source, _ in body:
                self.edge(source, node, "back")
            done = self.block(node.orelse, [(node, "done")], frame) if node.orelse else [(node, "done")]
            return done + breaks
        if isinstance(node, (nodes.With, nodes.AsyncWith)):
            self.raises(node, frame)
            return self.block(node.body, [(node, "enter")], frame)
        if isinstance(node, (nodes.Try, nodes.TryStar)):
            return self.try_(node, frame)
        if isinstance(node, nodes.Match):
            exits = []
            for case in node.cases:
                exits += self.block(case.body, [(node, "case")], frame)
            last = node.cases[-1].pattern if node.cases else None
            wildcard = isinstance(last, nodes.MatchAs) and last.pattern is None and last.name is None
            return exits if wildcard else [*exits, (node, "nomatch")]
        if not isinstance(node, (*FUNCTION, nodes.ClassDef)) and self.may_raise(node):
            self.raises(node, frame)
        return [(node, "next")]

    def try_(self, node, frame: Frame):
        final = node.finalbody[0] if node.finalbody else None
        entry = [(source, kind) for source in self.graph.predecessors(node) for kind in self.graph.edges[source, node]["kinds"]]
        self.graph.remove_node(node)  # control enters the body directly
        outer = frame.handlers[-1] if frame.handlers else [RAISE]
        if final is not None:
            frame.finals.append(final)
        # Which handler applies is decided at run time, so an exception in the
        # body may reach any of them; unless one catches everything it may also
        # pass them all (through finally, else outward).
        escape = [final] if final is not None else list(outer)
        targets = list(node.handlers) + ([] if any(catches_all(h) for h in node.handlers) else escape)
        frame.handlers.append(targets)
        body = self.block(node.body, entry, frame)
        frame.handlers.pop()
        # Exceptions in else and in handlers are not caught by this try.
        frame.handlers.append(escape)
        exits = self.block(node.orelse, body, frame) if node.orelse else body
        for handler in node.handlers:
            exits += self.block(handler.body, [(handler, "next")], frame)
        frame.handlers.pop()
        if final is None:
            return exits
        frame.finals.pop()
        entered = self.graph.predecessors(final) if final in self.graph else []
        entered_by = set().union(*(self.graph.edges[source, final]["kinds"] for source in entered))
        after = self.block(node.finalbody, exits, frame)
        # Leaving finally continues whatever entered it: a return goes on to
        # the next finally or EXIT, an exception goes on outward.
        for source, _ in after:
            if entered_by & {"exception", "raise", "reraise"}:
                self.raises(source, frame, "reraise")
            if "return" in entered_by:
                self.edge(source, frame.finals[-1] if frame.finals else EXIT, "return")
        return after

    @staticmethod
    def ends(node) -> bool:
        return isinstance(node, (nodes.Return, nodes.Raise, nodes.Break, nodes.Continue))

    # Questions --------------------------------------------------------------------

    def statements(self) -> list:
        return [node for node in self.graph if node not in (ENTRY, EXIT, RAISE)]

    def escape(self, start, avoid) -> list | None:
        """A path from ``start`` to ``EXIT`` or ``RAISE`` that passes none of
        ``avoid``, or None when every path passes one of them."""
        blocked = set(avoid) - {start}
        graph = self.graph.subgraph(node for node in self.graph if node not in blocked)
        best = None
        for end in ENDS:
            try:
                path = nx.shortest_path(graph, start, end)
            except nx.NetworkXNoPath, nx.NodeNotFound:
                continue
            if best is None or len(path) < len(best):
                best = path
        return best

    def dominates(self, first, second) -> bool:
        """Every path from ``ENTRY`` to ``second`` passes ``first``."""
        if first is second:
            return True
        graph = self.graph.subgraph(node for node in self.graph if node is not first)
        return second in self.graph and not nx.has_path(graph, ENTRY, second)

    def between(self, first, second) -> set:
        """Statements on some path from ``first`` to ``second`` (exclusive)."""
        after = nx.descendants(self.graph, first)
        before = nx.ancestors(self.graph, second)
        return (after & before) - {first, second}

    def kind(self, source, target) -> str:
        return "/".join(sorted(self.graph.edges[source, target]["kinds"]))

    def after(self, node) -> list:
        """Where control goes when ``node`` completes without raising."""
        return [target for target in self.graph.successors(node) if self.graph.edges[node, target]["kinds"] - {"exception"}]

    def label(self, node) -> str:
        if isinstance(node, str):
            return node
        text = node.as_string().splitlines()[0]
        if isinstance(node, (nodes.If, nodes.While)):
            text = f"{'if' if isinstance(node, nodes.If) else 'while'} {node.test.as_string()}"
        elif isinstance(node, (nodes.For, nodes.AsyncFor)):
            text = f"for {node.target.as_string()} in {node.iter.as_string()}"
        elif isinstance(node, (nodes.With, nodes.AsyncWith)):
            text = "with " + ", ".join(item.as_string() for item, _ in node.items)
        elif isinstance(node, nodes.ExceptHandler):
            text = f"except {node.type.as_string() if node.type else ''}".strip()
        elif isinstance(node, nodes.Match):
            text = f"match {node.subject.as_string()}"
        return f"{text[:70]} (line {node.lineno})"


def catches_all(handler) -> bool:
    return handler.type is None or (isinstance(handler.type, nodes.Name) and handler.type.name in {"Exception", "BaseException"})


def build(function) -> CFG:
    return CFG(function)
